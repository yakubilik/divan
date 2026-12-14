"""Provider choices, auxiliary calls and bounded history, with dummy accounts only."""
import asyncio
import json
from pathlib import Path
import shutil
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from divan import naming, recap, session, hermes
from divan.db import DB
from divan.errors import Err
from divan.providers import codex
from divan.providers.base import ProviderConfig, TurnResult
from divan.providers.claude import ClaudeProvider
from divan.security import PathPolicy
from divan.server import Server

CAT = {
    'claude': {'models': [{'id': 'opus', 'efforts': ['low', 'high']},
                           {'id': 'haiku', 'efforts': []}],
               'efforts': ['low', 'high'], 'perm_modes': ['bypass']},
    'codex': {'models': [{'id': 'sample', 'efforts': ['minimal', 'high'], 'default_effort': 'minimal'}],
              'efforts': ['low', 'high'], 'perm_modes': ['bypass']},
}


@pytest.mark.skipif(sys.platform == 'win32', reason='POSIX process groups')
@pytest.mark.parametrize('ending', ['cancel', 'timeout'])
def test_naming_reaps_owned_process_on_cancel_and_timeout(monkeypatch, ending):
    from divan import processes

    async def run():
        entered = asyncio.Event()

        async def communicate():
            entered.set()
            await asyncio.Event().wait()

        proc = SimpleNamespace(pid=123456789, returncode=None, stdout=None, stderr=None,
                               communicate=communicate, wait=AsyncMock())
        spawn = AsyncMock(return_value=proc)
        monkeypatch.setattr(processes.asyncio, 'create_subprocess_exec', spawn)
        signals = []

        def stop_group(pid, sig):
            assert pid == proc.pid
            signals.append(sig)
            proc.returncode = -15

        monkeypatch.setattr(processes.os, 'killpg', stop_group)
        monkeypatch.setattr(naming.tools, 'find_cli', lambda _: 'dummy-cli')
        monkeypatch.setattr(naming, 'TIMEOUT_S', .02 if ending == 'timeout' else 10)
        task = asyncio.create_task(naming.call('Dummy', 'Dummy', {}, provider='claude'))
        await entered.wait()
        if ending == 'cancel':
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            assert await task is None
        assert signals == [processes.signal.SIGTERM, processes.signal.SIGKILL]
        assert spawn.call_args.kwargs['start_new_session'] is True
        proc.wait.assert_awaited()

    asyncio.run(run())


@pytest.fixture
def server(tmp_path):
    srv = Server.__new__(Server)
    srv.cfg = SimpleNamespace(demo=False, person_names=lambda: {})
    srv.db = DB(tmp_path / 'chat.db')
    srv.policy = PathPolicy([str(tmp_path)], [])
    srv.sessions = SimpleNamespace(peek=lambda cid: None)
    srv.broadcast = AsyncMock()
    srv._live_account = AsyncMock(return_value=None)
    srv._owner = lambda *a: None
    srv.catalog = lambda: CAT
    srv.warm_models = AsyncMock()
    srv.new_chat_cwd = lambda: str(tmp_path)
    srv.accounts = {f'default-{p}': SimpleNamespace(
        id=f'default-{p}', provider=p, home=str(tmp_path / p), plan='subscription', api_key=None,
        env=lambda p=p: {'CODEX_HOME' if p == 'codex' else 'CLAUDE_CONFIG_DIR': str(tmp_path / p)})
        for p in CAT}
    srv.pool = SimpleNamespace(state=lambda *a: SimpleNamespace(blocked=False))
    yield srv
    srv.db._c.close()


def test_create_update_validate_limits_before_mutation_and_preserve_old_rows(server):
    async def run():
        for value in (0, -1, True, '3', float('nan'), float('inf')):
            with pytest.raises(Err, match='positive finite'):
                await server.h_chat_create(None, {'provider': 'claude', 'max_budget_usd': value})
        with pytest.raises(Err, match='integer'):
            await server.h_chat_create(None, {'max_turns': 1.5})
        for key in ('max_turns', 'max_budget_usd'):
            with pytest.raises(Err) as caught:
                await server.h_chat_create(None, {'provider': 'codex', key: 2})
            assert caught.value.code == 'unsupported_limits'
        chat = await server.h_chat_create(None, {'provider': 'claude', 'max_turns': 3, 'max_budget_usd': 2.5})
        assert (chat['max_turns'], chat['max_budget_usd']) == (3, 2.5)
        with pytest.raises(Err):
            await server.h_chat_update(None, {'chat_id': chat['id'], 'max_turns': 0, 'title': 'changed'})
        assert server.db.get_chat(chat['id'])['title'] == chat['title']
        moved = await server.h_chat_update(None, {'chat_id': chat['id'], 'provider': 'codex'})
        assert moved['model'] == 'sample' and moved['effort'] == 'minimal'
        assert moved['max_turns'] is None and moved['max_budget_usd'] is None
        old = server.db.create_chat(provider='codex', model='retired', effort='old',
                                    max_turns=3, max_budget_usd=7, cwd=server.new_chat_cwd())
        renamed = await server.h_chat_update(None, {'chat_id': old['id'], 'title': 'Kept history'})
        assert (renamed['max_turns'], renamed['max_budget_usd'], renamed['effort']) == (3, 7, 'old')
        # Older phone builds echo both saved cap fields even on a title-only edit.
        payload = {key: renamed.get(key) for key in ('provider', 'model', 'effort', 'perm_mode',
                   'cwd', 'group_id', 'max_turns', 'max_budget_usd', 'pool_pinned')}
        saved = await server.h_chat_update(None, {**payload, 'chat_id': old['id'], 'title': 'From phone'})
        assert (saved['title'], saved['max_turns'], saved['max_budget_usd']) == ('From phone', 3, 7)
        with pytest.raises(Err):
            await server.h_chat_update(None, {'chat_id': old['id'], 'max_turns': 4})
        cleared = await server.h_chat_update(None, {'chat_id': old['id'], 'max_turns': None})
        assert cleared['max_turns'] is None and cleared['max_budget_usd'] == 7
        moved = await server.h_chat_update(None, {'chat_id': old['id'], 'provider': 'claude'})
        assert moved['max_budget_usd'] is None
    asyncio.run(run())


@pytest.mark.parametrize('key,value,accepted', [
    ('max_turns', 1, True),
    ('max_budget_usd', 1, True),
    ('max_budget_usd', 1.0, True),
    ('max_turns', 1.0, False),
    ('max_turns', True, False),
    ('max_budget_usd', True, False),
    ('max_turns', '1', False),
    ('max_budget_usd', '1', False),
    ('max_turns', 2, False),
    ('max_budget_usd', 2, False),
    ('max_turns', 10**400, False),
    ('max_budget_usd', float('nan'), False),
    ('max_budget_usd', float('inf'), False),
])
def test_legacy_codex_caps_accept_only_valid_unchanged_echoes(server, key, value, accepted):
    async def run():
        chat = server.db.create_chat(provider='codex', model='sample', max_turns=1,
                                    max_budget_usd=1, cwd=server.new_chat_cwd())
        patch = {'chat_id': chat['id'], 'title': 'From phone', key: value}
        if accepted:
            saved = await server.h_chat_update(None, patch)
            assert saved['title'] == 'From phone'
            assert (saved['max_turns'], saved['max_budget_usd']) == (1, 1)
        else:
            with pytest.raises(Err) as caught:
                await server.h_chat_update(None, patch)
            assert caught.value.code == 'unsupported_limits'
            assert server.db.get_chat(chat['id']) == chat
        cleared = await server.h_chat_update(None, {
            'chat_id': chat['id'], 'max_turns': None, 'max_budget_usd': None})
        assert cleared['max_turns'] is None and cleared['max_budget_usd'] is None
        with pytest.raises(Err) as caught:
            await server.h_chat_update(None, {'chat_id': chat['id'], key: 1})
        assert caught.value.code == 'unsupported_limits'
    asyncio.run(run())


def test_provider_switch_clears_valid_echoed_caps_and_validates_new_caps(server):
    async def run():
        chat = await server.h_chat_create(None, {'max_turns': 1, 'max_budget_usd': 1})
        saved = await server.h_chat_update(None, {'chat_id': chat['id'], 'provider': 'codex',
                                                  'max_turns': 1, 'max_budget_usd': 1})
        assert saved['provider'] == 'codex'
        assert saved['max_turns'] is None and saved['max_budget_usd'] is None
        old = server.db.create_chat(provider='codex', model='sample', max_turns=1,
                                    max_budget_usd=1, cwd=server.new_chat_cwd())
        for invalid in ({'max_turns': 1.0}, {'max_budget_usd': True}):
            with pytest.raises(Err) as caught:
                await server.h_chat_update(None, {'chat_id': old['id'], 'provider': 'claude', **invalid})
            assert caught.value.code == 'invalid_limit'
            assert server.db.get_chat(old['id']) == old
        saved = await server.h_chat_update(None, {'chat_id': old['id'], 'provider': 'claude',
                                                 'max_turns': 1, 'max_budget_usd': 1})
        assert (saved['provider'], saved['max_turns'], saved['max_budget_usd']) == ('claude', 1, 1)
    asyncio.run(run())


def test_model_effort_is_authoritative_on_create_update_and_adapters(server, monkeypatch, tmp_path):
    monkeypatch.setattr(codex.CodexProvider, 'catalog', staticmethod(lambda: CAT['codex']))
    monkeypatch.setattr(ClaudeProvider, 'catalog', staticmethod(lambda: CAT['claude']))

    async def run():
        chat = await server.h_chat_create(None, {'model': 'haiku', 'effort': 'high'})
        assert chat['effort'] is None
        chat = await server.h_chat_update(None, {'chat_id': chat['id'], 'effort': 'high'})
        assert chat['effort'] is None
        chat = await server.h_chat_update(None, {'chat_id': chat['id'], 'model': 'opus', 'effort': 'low'})
        assert chat['effort'] == 'low'
        chat = await server.h_chat_update(None, {'chat_id': chat['id'], 'model': 'haiku'})
        assert chat['effort'] is None
        with pytest.raises(Err) as caught:
            await server.h_chat_create(None, {'model': 'absent'})
        assert caught.value.code == 'unknown_model'
        chat = await server.h_chat_create(None, {'provider': 'codex', 'effort': 'minimal'})
        cfg = ProviderConfig(model=chat['model'], effort=chat['effort'], perm_mode='bypass',
                             cwd=str(tmp_path), session_id='dummy')
        p = codex.CodexProvider(cfg, AsyncMock(), AsyncMock())
        p._ensure = AsyncMock()
        p._call = AsyncMock(return_value={'turn': {'id': 'one'}})
        p._finish_turn = AsyncMock(return_value=TurnResult('dummy', None, None, None, None))
        await p.run('hello')
        assert p._call.call_args.args[1]['effort'] == 'minimal'
        # An old saved Haiku row must not send its obsolete effort to the SDK.
        cfg.model, cfg.effort = 'haiku', 'high'
        p = ClaudeProvider(cfg, AsyncMock(), AsyncMock())
        monkeypatch.setattr(p, '_env', lambda: {})
        assert p._options().effort is None
    asyncio.run(run())


def test_a_model_the_list_has_not_brought_yet_is_waited_for_not_refused(server):
    # Right after a restart: only the fallback default, until the live list arrives.
    live = {**CAT, 'claude': {**CAT['claude'], 'models': [{'id': 'opus', 'efforts': ['high']}]}}
    seen = {'cat': live}
    server.catalog = lambda: seen['cat']

    async def arrives(only=None, wait=3):
        seen['cat'] = CAT
    server.warm_models = AsyncMock(side_effect=arrives)

    async def run():
        chat = await server.h_chat_create(None, {'model': 'haiku'})
        assert chat['model'] == 'haiku'
        server.warm_models.assert_awaited_once_with('claude', wait=30)
        with pytest.raises(Err) as caught:
            await server.h_chat_create(None, {'model': 'absent'})
        assert caught.value.code == 'unknown_model'
    asyncio.run(run())


def test_mobile_settings_payloads_preserve_legacy_rows_and_validate_new_choices(server):
    root = Path(__file__).resolve().parents[2]
    node = shutil.which('node')
    script = root / 'app/scripts/test-provider-settings.cjs'
    if not node or not script.is_file() or not (root / 'app/node_modules/react-test-renderer').exists():
        pytest.skip('Mobile payload integration requires its app fixture, Node and installed app dependencies')
    result = subprocess.run([node, str(script), '--payloads'],
                            input=server.new_chat_cwd(), text=True, capture_output=True,
                            cwd=root, timeout=30)
    assert result.returncode == 0, result.stdout + result.stderr
    fixtures = json.loads(result.stdout.splitlines()[-1])
    server.catalog = lambda: fixtures['catalog']

    async def run():
        assert len(fixtures['cases']) == 6
        for case in fixtures['cases']:
            row = {k: v for k, v in case['chat'].items() if k != 'id'}
            chat = server.db.create_chat(**row)
            saved = await server.h_chat_update(None, {'chat_id': chat['id'], **case['patch']})
            assert (saved['model'], saved['effort']) == (chat['model'], chat['effort'])
            assert (saved['max_turns'], saved['max_budget_usd']) == (3, 2.5)
            assert saved['perm_mode'] == case['patch']['perm_mode']
            # Repeated old fields are compatible; newly chosen invalid values
            # still reject the complete request before even its title changes.
            invalid = [({'model': 'another-retired'}, 'unknown_model'),
                       ({'effort': 'unsupported'},
                        'unknown_model' if chat['model'] == 'retired' else 'unknown_effort')]
            if chat['model'] == 'haiku':
                invalid = invalid[:1]
            for patch, code in invalid:
                before = server.db.get_chat(chat['id'])
                with pytest.raises(Err) as caught:
                    await server.h_chat_update(None, {'chat_id': chat['id'], 'title': 'Not saved', **patch})
                assert caught.value.code == code
                assert server.db.get_chat(chat['id']) == before
            model = 'next' if chat['provider'] == 'codex' else 'haiku'
            chosen = await server.h_chat_update(None, {'chat_id': chat['id'], 'model': model, 'effort': None})
            assert chosen['model'] == model
            assert chosen['effort'] == ('minimal' if chat['provider'] == 'codex' else None)
            if chosen['provider'] == 'codex':
                with pytest.raises(Err) as caught:
                    await server.h_chat_update(None, {'chat_id': chat['id'], 'effort': 'unsupported'})
                assert caught.value.code == 'unknown_effort'
            else:
                assert (await server.h_chat_update(None, {'chat_id': chat['id'], 'effort': 'unsupported'}))['effort'] is None
        assert len(fixtures['selections']) == 2
        for case in fixtures['selections']:
            chat = server.db.create_chat(**{k: v for k, v in case['chat'].items() if k != 'id'})
            saved = await server.h_chat_update(None, {'chat_id': chat['id'], **case['patch']})
            assert saved['model'] == 'haiku' and saved['effort'] is None
    asyncio.run(run())


def test_codex_attachment_types_keep_text_paths_and_transcripts(tmp_path, monkeypatch):
    monkeypatch.setattr(codex.CodexProvider, 'catalog', staticmethod(lambda: CAT['codex']))
    async def run():
        cfg = ProviderConfig(model='dummy', effort=None, perm_mode='bypass', cwd=str(tmp_path), session_id='dummy')
        p = codex.CodexProvider(cfg, AsyncMock(), AsyncMock())
        p._ensure = AsyncMock()
        p._call = AsyncMock(return_value={})
        p._finish_turn = AsyncMock(return_value=None)
        files = []
        for kind in ('image', 'audio', 'text', 'pdf', 'video', 'file'):
            path = tmp_path / (kind + '.fixture')
            path.write_text('dummy')
            files.append({'path': str(path), 'kind': kind, **({'transcript': 'Spoken words'} if kind == 'audio' else {})})
        await p.run('Read the attachments', files)
        inputs = p._call.call_args.args[1]['input']
        assert inputs[1] == {'type': 'localImage', 'path': files[0]['path']}
        assert all(i['type'] == 'text' for i in inputs[2:])
        for item, attachment in zip(inputs[2:], files[1:]):
            assert attachment['path'] in item['text'] and '[' + attachment['kind'] + ']' in item['text']
        assert 'Transcript: Spoken words' in inputs[2]['text']
        p._call.reset_mock()
        with pytest.raises(ValueError, match='no longer available'):
            await p.run('Read', [{'path': str(tmp_path / 'missing'), 'kind': 'file'}])
        p._call.assert_not_called()
    asyncio.run(run())


def test_bounded_briefs_match_full_history_and_count_without_decoding(server):
    chat = server.db.create_chat(cwd=server.new_chat_cwd())
    cid = chat['id']
    for i in range(90):
        server.db.append_event(cid, 'message.user', {'text': f'Question {i}', 'attachments': [{'dummy': 'ignored'}]})
        server.db.append_event(cid, 'message.assistant', {'text': f'Answer {i}'})
    server.db.append_event(cid, 'message.user', {'text': '\n\t '})
    all_events = server.db.spoken(cid)
    assert server.db.said_count(cid) == 91
    for module, replies in ((naming, 1), (recap, recap._REPLIES)):
        events = server.db.brief_spoken(cid, module._FIRST, module._LAST, replies)
        assert len(events) <= module._FIRST + module._LAST + replies + 1
        current = 'Title' if module is naming else recap.Recap('Task', ['Earlier work'])
        assert module.brief(events, current) == module.brief(all_events, current)
        assert all(set(e['data']) == {'text'} for e in events)
    server.db.append_event(cid, 'message.assistant', {'text': 'x' * 20000})
    assert max(len(e['data']['text']) for e in server.db.brief_spoken(cid, 2, 4, 3)) == 8192


def test_auxiliary_calls_stay_on_codex_and_write_real_titles_and_recaps(server, monkeypatch, tmp_path):
    """The real session -> naming -> dummy CLI chain, including the first recap."""
    cli = tmp_path / 'fake-codex'
    import sys
    cli.write_text('#!' + sys.executable + '\n' + '''import json, sys, os
assert "exec" in sys.argv and "--ephemeral" in sys.argv
assert 'model_reasoning_effort="low"' in sys.argv
assert "CLAUDE_CONFIG_DIR" not in os.environ
assert os.environ["CODEX_HOME"].endswith("codex")
system = next(a for a in sys.argv if a.startswith("developer_instructions="))
text = "TASK: Fix the widget\\n- Added the widget" if "day's log" in system else "Fix the widget"
print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":text}}))
''')
    cli.chmod(0o700)
    requested = []
    def find_cli(provider):
        requested.append(provider)
        assert provider == 'codex'
        return str(cli)
    monkeypatch.setattr(naming.tools, 'find_cli', find_cli)
    chat = server.db.create_chat(provider='codex', model='sample', cwd=str(tmp_path))
    cid = chat['id']
    server.db.append_event(cid, 'message.user', {'text': 'Fix the widget'})
    s = session.ChatSession.__new__(session.ChatSession)
    s.db, s.chat_id, s.cfg, s.policy = server.db, cid, server.cfg, server.policy
    s.naming_env, s.broadcast = server._naming_env, server.broadcast
    s._renaming = s._recapping = None
    s._recap_again = False
    monkeypatch.setattr(server.db, 'spoken', lambda *a: pytest.fail('unbounded history'))
    async def run():
        monkeypatch.setattr(session, '_summaries', asyncio.Semaphore(2))
        s._recap_now()
        await s._recapping
        s._rename_if_due()
        await s._renaming
        assert server.db.get_chat(cid)['task'] == 'Fix the widget'
        assert server.db.get_chat(cid)['done'] == 'Added the widget'
        assert server.db.get_chat(cid)['title'].endswith('Fix the widget')
        assert requested == ['codex', 'codex']
        account = server.accounts['default-codex']
        account.plan = 'api'
        await s._sum_up()
        await s._rename(chat, 3)
        assert requested == ['codex', 'codex']
        account.plan = 'subscription'
        server.pool.state = lambda *a: SimpleNamespace(blocked=True)
        await s._sum_up()
        await s._rename(chat, 3)
        assert requested == ['codex', 'codex']
        provider = SimpleNamespace(name='codex', cfg=SimpleNamespace(account_id=None))
        monkeypatch.setattr(hermes, 'review', AsyncMock())
        await s._review(provider, None, {'memory'})
        hermes.review.assert_not_called()
        # Upstream first-message routing must not resolve a Claude account.
        server._account = lambda *a: pytest.fail('Codex routed through Claude')
        await server._route_first(cid, 'hello')
    asyncio.run(run())


def test_recaps_have_a_global_concurrency_bound_and_coalesce(server, monkeypatch):
    async def run():
        monkeypatch.setattr(session, '_summaries', asyncio.Semaphore(2))
        release = asyncio.Event()
        entered = asyncio.Event()
        active = peak = calls = 0
        async def ask(*a, **kw):
            nonlocal active, peak, calls
            active += 1
            calls += 1
            peak = max(peak, active)
            if active == 2:
                entered.set()
            await release.wait()
            active -= 1
            return recap.Recap('Work', [])
        monkeypatch.setattr(recap, 'ask', ask)
        sessions = []
        for i in range(5):
            s = session.ChatSession.__new__(session.ChatSession)
            s.db, s.cfg, s.broadcast = server.db, server.cfg, server.broadcast
            s.chat_id = server.db.create_chat(provider='codex', model='sample', cwd=server.new_chat_cwd())['id']
            s.naming_env = server._naming_env
            s._recapping, s._recap_again = None, False
            s._recap_now()
            sessions.append(s)
        await asyncio.wait_for(entered.wait(), 1)
        sessions[0]._recap_now()
        sessions[0]._recap_now()
        release.set()
        await asyncio.gather(*(s._recapping for s in sessions))
        assert peak == 2 and calls == 6
    asyncio.run(run())


def test_missing_codex_helpers_never_fall_back_to_claude(monkeypatch):
    requested = []
    def missing(provider):
        requested.append(provider)
        return None
    monkeypatch.setattr(naming.tools, 'find_cli', missing)
    assert asyncio.run(naming.ask('dummy', {}, provider='codex', model='sample')) is None
    assert asyncio.run(recap.ask('dummy', {}, provider='codex', model='sample')) is None
    assert requested == ['codex', 'codex']


def test_hermes_review_keeps_the_codex_provider_and_account(monkeypatch, tmp_path):
    monkeypatch.setattr(codex.CodexProvider, 'catalog', staticmethod(lambda: CAT['codex']))
    def cli(provider):
        assert provider == 'codex'
        return 'dummy-codex'
    monkeypatch.setattr(codex.tools, 'find_cli', cli)
    async def run_cli(argv, cwd, env):
        assert argv[:3] == ['dummy-codex', 'exec', 'fork']
        assert 'model_reasoning_effort="minimal"' in argv
        assert env['CODEX_HOME'] == str(tmp_path / 'codex')
        assert 'CLAUDE_CONFIG_DIR' not in env
        return json.dumps({'type': 'item.completed', 'item': {'id': 'memory-1',
            'type': 'mcp_tool_call', 'server': hermes.SERVER, 'tool': 'memory',
            'arguments': {'action': 'add'}, 'result': {'content': [{'text': 'Saved'}]}}}).encode()
    monkeypatch.setattr(hermes, 'run_review_cli', run_cli)
    monkeypatch.setattr(hermes, 'summary', lambda messages, notify: ['Saved memory'] if messages else [])
    p = codex.CodexProvider(ProviderConfig(model='sample', effort='minimal', perm_mode='bypass',
        cwd=str(tmp_path), session_id='dummy', account_home=str(tmp_path / 'codex')), AsyncMock(), AsyncMock())
    brain = SimpleNamespace(server={'command': 'dummy-hermes', 'args': []},
                            review={'prompts': {'memory': 'Review memory'}, 'notify': 'on'})
    assert asyncio.run(hermes.review(p, brain, {'memory'})) == ['Saved memory']


@pytest.mark.parametrize('outcome', ['success', 'graceful', 'timeout', 'cancel'])
def test_catalog_helper_is_reaped_on_every_exit(monkeypatch, outcome):
    async def run():
        class Process:
            returncode = None
            def __init__(self):
                self.terminated = self.killed = self.waited = False
                self.stdin = SimpleNamespace(write=lambda x: None, drain=AsyncMock())
                self.stdout = SimpleNamespace(readline=self.readline)
            async def readline(self):
                if outcome in ('success', 'graceful'):
                    return json.dumps({'id': 2, 'result': {'data': [{'id': 'sample',
                        'supportedReasoningEfforts': [{'reasoningEffort': 'minimal'}],
                        'defaultReasoningEffort': 'minimal'}]}}).encode()
                await asyncio.Event().wait()
            def terminate(self):
                self.terminated = True
                if outcome == 'graceful':
                    self.returncode = 0
            def kill(self):
                self.killed = True
                self.returncode = -9
            async def wait(self):
                if self.returncode is None:
                    raise asyncio.TimeoutError
                self.waited = True
                return self.returncode
        proc = Process()
        monkeypatch.setattr(codex.tools, 'find_cli', lambda p: 'dummy-codex')
        spawn = AsyncMock(return_value=proc)
        monkeypatch.setattr(codex.asyncio, 'create_subprocess_exec', spawn)
        monkeypatch.setattr(codex, '_live_models', None)
        # A cancel must arrive before the timeout, even on a loaded machine.
        task = asyncio.create_task(codex.live_models(
            timeout=30 if outcome == 'cancel' else .01))
        if outcome == 'cancel':
            # The CLI is looked up in a thread first; cancel once the helper runs.
            while not spawn.await_count:
                await asyncio.sleep(0.001)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        else:
            result = await task
            assert bool(result) == (outcome in ('success', 'graceful'))
            if result:
                assert codex.CodexProvider.catalog()['models'][0]['efforts'] == ['minimal']
        assert proc.terminated and proc.waited
        assert proc.killed == (outcome != 'graceful')
    asyncio.run(run())


@pytest.mark.parametrize('model,effort,expected', [(None, None, ('opus', 'high')),
                                                  ('haiku', 'high', ('haiku', None)),
                                                  ('retired', 'ultra', ('opus', 'high'))])
def test_resident_saved_model_and_effort_are_normalized(server, model, effort, expected):
    async def go():
        chat = await server.open_as_agent({'provider': 'claude', 'model': model, 'effort': effort})
        assert (chat['model'], chat['effort']) == expected
    asyncio.run(go())


def test_routines_from_a_plain_chat_make_no_agent(server):
    async def go():
        plain = await server.h_chat_create(None, {'provider': 'claude'})
        await server._resident_for({'chat_id': plain['id']}, create=True)
        assert not server.db.get_chat(plain['id'])['pinned']
        assert (await server.h_resident_list(None, {}))['residents'] == []
        agent = await server.h_chat_create(None, {'provider': 'claude'})
        server.db.update_chat(agent['id'], agent_id='user:hermes')
        await server._resident_for({'chat_id': agent['id']}, create=True)
        assert server.db.get_chat(agent['id'])['pinned']
    asyncio.run(go())


def test_a_gemini_chat_that_changes_folder_starts_afresh_with_its_log(server, tmp_path):
    """An agy session keeps the folder it was opened in: a Gemini chat that moves opens a new
    one there, pointed at its own log, and a Gemini session kept for later is dropped too."""
    async def run():
        server.catalog = lambda: {**CAT, 'gemini': {'models': [{'id': 'gemini-4-neon-high', 'efforts': []}],
                                                    'efforts': [], 'perm_modes': ['bypass']}}
        server.accounts['default-gemini'] = SimpleNamespace(
            id='default-gemini', provider='gemini', home=None, plan='', api_key=None, env=lambda: {})
        handed = []
        server.sessions = SimpleNamespace(peek=lambda cid: None,
                                          get=lambda cid: SimpleNamespace(hand_off=handed.append))
        (tmp_path / 'a').mkdir()
        (tmp_path / 'b').mkdir()
        chat = server.db.create_chat(provider='gemini', model='gemini-4-neon-high', effort=None,
                                     perm_mode='bypass', cwd=str(tmp_path / 'a'), provider_session_id='gs1',
                                     account_id='default-gemini')
        server.db.update_chat(chat['id'], session_ids=json.dumps({'gemini:other': 'gs0', 'claude:x': 'c1'}))
        server.db.append_event(chat['id'], 'message.user', {'text': 'make the plan'})
        moved = await server.h_chat_update(None, {'chat_id': chat['id'], 'cwd': str(tmp_path / 'b')})
        assert moved['provider_session_id'] is None
        assert json.loads(moved['session_ids']) == {'claude:x': 'c1'}
        assert len(handed) == 1 and 'handoff-gemini-' in handed[0]
        log = Path(handed[0].split(' transcript at ', 1)[1].split(' .', 1)[0])
        assert 'make the plan' in log.read_text()
    asyncio.run(run())
