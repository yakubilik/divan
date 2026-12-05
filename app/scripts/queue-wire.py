"""Real session queue events with a gated dummy provider and an isolated home."""
import asyncio
import copy
import json
import inspect
import os
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock, patch


async def run(home, silent=False):
    from divan.config import Config
    from divan.db import DB
    from divan.providers.base import TurnResult
    from divan.providers.demo import DemoProvider
    from divan.session import ChatSession

    home.mkdir()
    db = DB(home / 'events.db')
    chat = db.create_chat(cwd=str(home), title='Queue fixture')
    cfg = Config()
    cfg.demo = True
    emitted, snapshots = [], []
    gates = [asyncio.Event() for _ in range(4)]
    entered = [asyncio.Event() for _ in range(4)]
    turns = 0

    async def record(event):
        emitted.append(copy.deepcopy(event))
        if event['event'] == 'turn.done' and turns == 1:
            snapshot('previous turn completed', [False, True, True])

    async def provider_run(provider, prompt, attachments=None):
        nonlocal turns
        turn = turns
        turns += 1
        entered[turn].set()
        await gates[turn].wait()
        await provider.emit('message.assistant', {'text': f'Answer {turn + 1}', 'segment': 0}, True)
        return TurnResult(None, None, None, 1, 1)

    def snapshot(name, expected):
        snapshots.append({'name': ('silent ' if silent else '') + name, 'events': copy.deepcopy(emitted),
                          'expected': expected[1:] if silent else expected})
        if not silent:
            first_waiter = next(i for i, event in enumerate(emitted)
                                if event['event'] == 'message.user' and event['data'].get('client_id') == 'second')
            snapshots.append({'name': 'cut-off ' + name, 'events': copy.deepcopy(emitted[first_waiter:]),
                              'expected': expected[1:]})

    session = ChatSession(chat, db, cfg, record, AsyncMock())
    for name in ('_recap_now', '_rename_if_due', '_review_if_due', '_note_skills'):
        setattr(session, name, lambda: None)
    try:
        with patch.object(DemoProvider, 'run', provider_run):
            await session.send('First dummy', [], client_id='first', silent=silent)
            await asyncio.wait_for(entered[0].wait(), 5)
            assert await session.send('Second dummy', [], client_id='second')
            assert await session.send('Third dummy', [], client_id='third')
            snapshot('waiting', [False, True, True])
            gates[0].set()
            await asyncio.wait_for(entered[1].wait(), 5)
            snapshot('second started', [False, False, True])
            await session.emit('message.assistant', {'text': 'Second turn still working', 'segment': 0}, True)
            snapshot('second still working', [False, False, True])
            gates[1].set()
            await asyncio.wait_for(entered[2].wait(), 5)
            snapshot('third started', [False, False, False])
            gates[2].set()
            await asyncio.wait_for(session.running, 5)
            snapshot('completed', [False, False, False])
            held = await session.hold('Held dummy', [], client_id='held')
            snapshot('restart held', [False, False, False, True])
            extra = {'seq': db.delivery(chat['id'], 'held')['seq']} if 'seq' in inspect.signature(session.release).parameters else {}
            await session.release(*held, **extra)
            await asyncio.wait_for(entered[3].wait(), 5)
            snapshot('restart released', [False, False, False, False])
            gates[3].set()
            await asyncio.wait_for(session.running, 5)
            snapshots.append({'name': 'cold completed history', 'events': db.events(chat['id']),
                              'expected': [False] * (3 if silent else 4)})
        return snapshots
    finally:
        for gate in gates:
            gate.set()
        await session.close()
        db._c.close()


async def fixtures(home):
    return [*await run(home / 'normal'), *await run(home / 'silent', silent=True)]


with tempfile.TemporaryDirectory(prefix='divan-queue-wire-') as directory:
    os.environ['DIVAN_HOME'] = directory
    print(json.dumps(asyncio.run(fixtures(Path(directory)))))
