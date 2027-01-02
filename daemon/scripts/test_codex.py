#!/usr/bin/env python3
"""Codex transport and structured approval regressions; no model calls."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from divan.config import Config
from divan.db import DB
from divan.providers.base import EXPIRED, ProviderConfig
from divan.providers.codex import CodexProvider
from divan.session import ChatSession
from divan.structured_approval import validate_response
from divan.errors import Err

CUA_BRAVE_CONFIRMATION = {
    'mode': 'form',
    'message': 'Allow Computer Use to use "Brave Browser"?',
    'serverName': 'cua_repl',
    'requestedSchema': {'type': 'object', 'properties': {}},
    'kind': 'mcp_elicitation',
}


class CodexTests(unittest.IsolatedAsyncioTestCase):
    def provider(self, session='existing'):
        async def emit(*args): pass
        async def approval(*args): return 'deny'
        return CodexProvider(ProviderConfig(model='test', effort=None, perm_mode='auto-edit',
            cwd=tempfile.gettempdir(), session_id=session, preamble='Divan context',
            agent_prompt='Hermes instructions'), emit, approval)

    async def test_large_resume_and_instructions(self):
        with tempfile.TemporaryDirectory() as d:
            cli = Path(d) / 'fake-codex'
            cli.write_text('#!' + sys.executable + '\n' + '''import json, sys
for line in sys.stdin:
 m=json.loads(line)
 if 'id' not in m: continue
 if m['method']=='initialize': r={}
 else:
  assert m['method']=='thread/resume'
  assert m['params']['developerInstructions']=='Divan context\\n\\nHermes instructions'
  r={'thread': {'id': m['params']['threadId'], 'history': 'x'*250000}}
 print(json.dumps({'id':m['id'],'result':r}), flush=True)
''')
            cli.chmod(0o700)
            p = self.provider()
            with patch('divan.providers.codex.tools.find_cli', return_value=str(cli)):
                try:
                    await asyncio.wait_for(p._ensure(), 5)
                    self.assertEqual(p._thread_id, 'existing')
                    self.assertFalse(p._reader.done())
                finally:
                    await p.close()

    async def test_failed_resume_does_not_start_empty_thread(self):
        p = self.provider()
        calls = []
        async def rpc(method, params, **kwargs):
            calls.append(method)
            if method == 'thread/resume': raise RuntimeError('missing thread')
            return {}
        async def send(*args): pass
        p._call = rpc
        p._send = send
        with patch('divan.providers.codex.tools.find_cli', return_value='/usr/bin/false'):
            try:
                with self.assertRaisesRegex(RuntimeError, 'history was preserved'):
                    await p._ensure()
                self.assertNotIn('thread/start', calls)
            finally: await p.close()

    async def test_elicitation_reaches_client_and_returns_content(self):
        p = self.provider()
        sent = []
        async def send(msg): sent.append(msg)
        async def approval(tool, request, reason):
            self.assertEqual(request['kind'], 'mcp_elicitation')
            return {'decision': 'allow', 'response': {'content': {'confirmed': True}}}
        p._send, p.approval = send, approval
        await p._server_request(7, 'mcpServer/elicitation/request', {
            'mode':'form', 'message':'Confirm', 'requestedSchema': {
                'type':'object','properties':{'confirmed':{'type':'boolean'}},'required':['confirmed']}})
        self.assertEqual(sent, [{'id':7,'result':{'action':'accept','content':{'confirmed':True}}}])

    async def test_question_answer_and_decline(self):
        p = self.provider()
        sent=[]
        async def send(msg): sent.append(msg)
        async def approval(*args):
            return {'decision':'allow','response':{'answers':{'q':{'answers':['Other answer']}}}}
        p._send,p.approval=send,approval
        params={'questions':[{'id':'q','question':'Which?', 'isOther':True,'options':[{'label':'One'}]}]}
        await p._server_request(8,'item/tool/requestUserInput',params)
        self.assertEqual(sent[-1]['result']['answers']['q']['answers'],['Other answer'])
        async def deny(*args): return 'deny'
        p.approval=deny
        await p._server_request(9,'item/tool/requestUserInput',params)
        self.assertIn('error',sent[-1])

    async def test_session_validates_before_resolving_without_saving_answers(self):
        from divan.session import ChatSession
        s = ChatSession.__new__(ChatSession)
        request = {'kind':'mcp_elicitation','mode':'form','requestedSchema':{
            'type':'object','properties':{'confirmed':{'type':'boolean'}},'required':['confirmed']}}
        future = asyncio.get_running_loop().create_future()
        s.pending = {'request':future}
        s._approval_inputs = {'request':request}
        s._approval_structured = {'request':True}
        with self.assertRaises(Err):
            s.respond('request','allow',{'content':{'confirmed':'wrong type'}})
        self.assertFalse(future.done())
        self.assertTrue(s.respond('request','allow',{'content':{'confirmed':True}}))
        self.assertEqual((await future)['response']['content'],{'confirmed':True})
        self.assertFalse(s.respond('request','deny'))

    def test_write_only_field_is_supported(self):
        request = {'kind':'mcp_elicitation','mode':'form','requestedSchema':{
            'type':'object','properties':{'password':{'type':'string','writeOnly':True}},'required':['password']}}
        value = validate_response(request,'allow',{'content':{'password':'test-secret'}})
        self.assertEqual(value['response']['content'],{'password':'test-secret'})

    def test_invalid_form_response_does_not_leak_value(self):
        request={'kind':'mcp_elicitation','mode':'form','requestedSchema':{
            'type':'object','properties':{'count':{'type':'integer'}},'required':['count']}}
        with self.assertRaises(Err) as result:
            validate_response(request,'allow',{'content':{'count':'secret-value'}})
        self.assertNotIn('secret-value',str(result.exception))

    async def test_computer_use_app_permission_honors_bypass_without_approval_card(self):
        with tempfile.TemporaryDirectory() as d:
            db = DB(Path(d) / 'db.sqlite')
            try:
                cfg = Config()
                cfg.approval_timeout_s = 0.02
                emitted = []
                async def broadcast(msg):
                    emitted.append(msg)
                async def notify(*_args):
                    pass
                chat = db.create_chat(provider='codex', model='test', effort=None,
                                      perm_mode='bypass', cwd=d)
                session = ChatSession(chat, db, cfg, broadcast, notify)

                sent = []
                approval = AsyncMock(side_effect=session._approval)
                p = CodexProvider(ProviderConfig(model='test', effort=None, perm_mode='bypass',
                                                 cwd=d, session_id='existing',
                                                 approval_timeout_s=0.02),
                                  session.emit, approval)
                p._send = AsyncMock(side_effect=lambda msg: sent.append(msg))

                await p._server_request(11, 'mcpServer/elicitation/request', dict(CUA_BRAVE_CONFIRMATION))
                self.assertEqual(approval.await_count, 0)
                self.assertEqual(sent, [{'id': 11, 'result': {'action': 'accept', 'content': {}}}])
                self.assertEqual([m['event'] for m in emitted
                                  if m.get('event', '').startswith('approval.') or m.get('event') == 'turn.error'], [])
                self.assertEqual([e['event'] for e in db.events(session.chat_id)
                                  if e['event'].startswith('approval.')], [])
            finally:
                db._c.close()

    async def test_computer_use_app_permission_requires_approval_outside_bypass(self):
        for mode in ('suggest', 'auto-edit', 'full-auto'):
            p = self.provider()
            p.cfg.perm_mode = mode
            sent = []
            approval = AsyncMock(return_value={'decision': 'allow', 'response': {'content': {}}})
            p._send = AsyncMock(side_effect=lambda msg: sent.append(msg))
            p.approval = approval
            await p._server_request(21, 'mcpServer/elicitation/request', dict(CUA_BRAVE_CONFIRMATION))
            approval.assert_awaited_once_with('MCP', CUA_BRAVE_CONFIRMATION, None)
            self.assertEqual(sent, [{'id': 21, 'result': {'action': 'accept', 'content': {}}}])

        # A decline is answered as one.
        p = self.provider()
        p.cfg.perm_mode = 'auto-edit'
        sent = []
        p._send = AsyncMock(side_effect=lambda msg: sent.append(msg))
        p.approval = AsyncMock(return_value='deny')
        await p._server_request(22, 'mcpServer/elicitation/request', dict(CUA_BRAVE_CONFIRMATION))
        self.assertEqual(sent[-1], {'id': 22, 'result': {'action': 'decline', 'content': None}})

        # Cancelled, as when the daemon goes, it is not answered: a CLI kept
        # through the restart puts the question to the next daemon.
        p.approval = AsyncMock(side_effect=asyncio.CancelledError())
        with self.assertRaises(asyncio.CancelledError):
            await p._server_request(23, 'mcpServer/elicitation/request', dict(CUA_BRAVE_CONFIRMATION))
        self.assertEqual([m['id'] for m in sent], [22])

        # Timeout through ChatSession._approval still records expiry and declines the elicitation.
        with tempfile.TemporaryDirectory() as d:
            db = DB(Path(d) / 'db.sqlite')
            try:
                cfg = Config()
                cfg.approval_timeout_s = 0.02
                async def noop(*_args):
                    pass
                chat = db.create_chat(provider='codex', model='test', effort=None,
                                      perm_mode='auto-edit', cwd=d)
                session = ChatSession(chat, db, cfg, noop, noop)
                p = CodexProvider(ProviderConfig(model='test', effort=None, perm_mode='auto-edit',
                                                 cwd=d, session_id='existing',
                                                 approval_timeout_s=0.02),
                                  session.emit, session._approval)
                timed_out = []
                p._send = AsyncMock(side_effect=lambda msg: timed_out.append(msg))
                await p._server_request(24, 'mcpServer/elicitation/request', dict(CUA_BRAVE_CONFIRMATION))
                self.assertEqual(timed_out, [{'id': 24, 'result': {'action': 'decline', 'content': None}}])
                resolved = [e['data'] for e in db.events(session.chat_id) if e['event'] == 'approval.resolved']
                self.assertEqual(len(resolved), 1)
                self.assertEqual((resolved[0]['decision'], resolved[0]['why']), (EXPIRED, 'timeout'))
            finally:
                db._c.close()

    async def test_other_elicitations_stay_interactive_and_malformed_requests_fail_in_bypass(self):
        interactive_cases = [
            # Nonempty form on cua_repl
            ('mcpServer/elicitation/request', {
                **CUA_BRAVE_CONFIRMATION,
                'requestedSchema': {'type': 'object', 'properties': {'confirm': {'type': 'boolean'}},
                                    'required': ['confirm']},
            }),
            # URL flow on cua_repl
            ('mcpServer/elicitation/request', {
                'mode': 'url',
                'message': CUA_BRAVE_CONFIRMATION['message'],
                'serverName': 'cua_repl',
                'url': 'https://example.com/authorize',
            }),
            # requestUserInput
            ('item/tool/requestUserInput', {
                'questions': [{'id': 'q', 'question': CUA_BRAVE_CONFIRMATION['message'],
                               'options': [{'label': 'Allow'}]}],
            }),
            # Unknown or missing serverName with the Computer Use prompt
            ('mcpServer/elicitation/request', {**CUA_BRAVE_CONFIRMATION, 'serverName': 'other_server'}),
            ('mcpServer/elicitation/request', {k: v for k, v in CUA_BRAVE_CONFIRMATION.items() if k != 'serverName'}),
            # Unrelated empty MCP confirmations (both on cua_repl and on other servers)
            ('mcpServer/elicitation/request', {**CUA_BRAVE_CONFIRMATION, 'message': 'Confirm submitting this form?'}),
            ('mcpServer/elicitation/request', {**CUA_BRAVE_CONFIRMATION,
                                               'message': 'Allow Computer Use to use "Brave" and "Mail"?'}),
            ('mcpServer/elicitation/request', {**CUA_BRAVE_CONFIRMATION, 'serverName': 'payments',
                                               'message': 'Confirm transfer?'}),
        ]
        for idx, (method, params) in enumerate(interactive_cases, start=30):
            p = self.provider()
            p.cfg.perm_mode = 'bypass'
            sent = []
            approval = AsyncMock(return_value='deny')
            p._send = AsyncMock(side_effect=lambda msg: sent.append(msg))
            p.approval = approval
            await p._server_request(idx, method, params)
            self.assertEqual(approval.await_count, 1, f'case {idx} should stay interactive: {params}')
            if method == 'mcpServer/elicitation/request':
                self.assertEqual(sent, [{'id': idx, 'result': {'action': 'decline', 'content': None}}])
            else:
                self.assertIn('error', sent[0])

        malformed_cases = [
            {k: v for k, v in CUA_BRAVE_CONFIRMATION.items() if k != 'requestedSchema'},
            {**CUA_BRAVE_CONFIRMATION, 'mode': 'dialog'},
            {**CUA_BRAVE_CONFIRMATION, 'requestedSchema': {'type': 'string'}},
            {**CUA_BRAVE_CONFIRMATION, 'requestedSchema': {'type': 'object', 'properties': {}, 'minProperties': 0}},
            {**CUA_BRAVE_CONFIRMATION, 'requestedSchema': {'type': 'object', 'properties': {}, 'required': 'bad'}},
        ]
        for idx, params in enumerate(malformed_cases, start=50):
            p = self.provider()
            p.cfg.perm_mode = 'bypass'
            sent, errors = [], []
            async def emit(event, data, _persist):
                if event == 'turn.error':
                    errors.append(data['message'])
            approval = AsyncMock(return_value={'decision': 'allow', 'response': {'content': {}}})
            p.emit = emit
            p.approval = approval
            p._send = AsyncMock(side_effect=lambda msg: sent.append(msg))
            await p._server_request(idx, 'mcpServer/elicitation/request', params)
            self.assertEqual(approval.await_count, 0, f'malformed case {idx} should not ask approval')
            self.assertEqual(len(errors), 1, f'malformed case {idx} should emit turn.error')
            self.assertEqual(sent, [{'id': idx, 'result': {'action': 'cancel', 'content': None}}])

    async def test_permissions_and_file_change_approvals_describe_targets_and_refuse_empty(self):
        with tempfile.TemporaryDirectory() as d:
            db = DB(Path(d) / 'db.sqlite')
            try:
                cfg = Config()
                cfg.approval_timeout_s = 1.0
                requested = []

                async def broadcast(msg):
                    if msg.get('event') == 'approval.request':
                        requested.append(msg['data'])

                async def noop(*_args):
                    pass

                chat = db.create_chat(provider='codex', model='test', effort=None,
                                      perm_mode='suggest', cwd=d)
                session = ChatSession(chat, db, cfg, broadcast, noop)
                p = CodexProvider(ProviderConfig(model='test', effort=None, perm_mode='suggest',
                                                 cwd=d, session_id='existing'),
                                  session.emit, session._approval)
                sent = []
                p._send = AsyncMock(side_effect=lambda msg: sent.append(msg))

                # Empty permissions object is declined without asking.
                await p._server_request(60, 'item/permissions/requestApproval', {'permissions': {}})
                self.assertEqual(sent[-1], {'id': 60, 'result': {'permissions': {}, 'scope': 'turn'}})
                self.assertEqual(requested, [])

                # File change without item paths or grantRoot is declined without asking.
                await p._server_request(61, 'item/fileChange/requestApproval', {'itemId': 'missing'})
                self.assertEqual(sent[-1], {'id': 61, 'result': {'decision': 'decline'}})
                self.assertEqual(requested, [])

                # Concrete permissions + reason appear in preview and description.
                perms = {'network': {'hosts': ['api.example.com']}, 'fileSystem': {'write': ['/tmp/build']}}
                task = asyncio.create_task(p._server_request(
                    62, 'item/permissions/requestApproval',
                    {'permissions': perms, 'reason': 'publish build artifact'}))
                await asyncio.sleep(0.02)
                self.assertEqual(len(requested), 1)
                self.assertIn('api.example.com', requested[-1]['preview'])
                self.assertIn('/tmp/build', requested[-1]['preview'])
                self.assertIn('publish build artifact', requested[-1]['preview'])
                self.assertTrue(session.respond(requested[-1]['request_id'], 'allow_session'))
                await task
                self.assertEqual(sent[-1], {'id': 62, 'result': {'permissions': perms, 'scope': 'session'}})

                # Started fileChange item supplies paths and diff to its approval card.
                await p._item({'id': 'fc-1', 'type': 'fileChange',
                               'changes': [{'path': 'src/main.py', 'diff': '+x = 1'}]}, started=True)
                task = asyncio.create_task(p._server_request(
                    63, 'item/fileChange/requestApproval',
                    {'itemId': 'fc-1', 'reason': 'write outside sandbox'}))
                await asyncio.sleep(0.02)
                self.assertEqual(len(requested), 2)
                self.assertEqual(requested[-1]['input']['file_path'], 'src/main.py')
                self.assertEqual(requested[-1]['input']['diff'], '+x = 1')
                self.assertIn('src/main.py', requested[-1]['preview'])
                self.assertIn('write outside sandbox', requested[-1]['preview'])
                self.assertTrue(session.respond(requested[-1]['request_id'], 'allow'))
                await task
                self.assertEqual(sent[-1], {'id': 63, 'result': {'decision': 'accept'}})
            finally:
                db._c.close()


if __name__ == '__main__': unittest.main()
