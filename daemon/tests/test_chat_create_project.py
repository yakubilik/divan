"""A chat opened from a product heading's + is that product's chat, for good."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from divan.db import DB
from divan.errors import Err
from divan.security import PathPolicy
from divan.server import Server

CAT = {'claude': {'models': [{'id': 'opus', 'efforts': ['high']}], 'efforts': ['high'],
                  'perm_modes': ['bypass']}}


@pytest.fixture
def server(tmp_path):
    srv = Server.__new__(Server)
    srv.cfg = SimpleNamespace(demo=False, person_names=lambda: {})
    srv.db = DB(tmp_path / 'chat.db')
    srv.policy = PathPolicy([str(tmp_path)], [])
    srv.broadcast = AsyncMock()
    srv._live_account = AsyncMock(return_value=None)
    srv._owner = lambda *a: None
    srv.catalog = lambda: CAT
    srv.new_chat_cwd = lambda: str(tmp_path)
    srv.accounts = {'default-claude': SimpleNamespace(id='default-claude', provider='claude',
                                                      home=str(tmp_path / 'claude'))}
    yield srv
    srv.db._c.close()


def test_project_heading_chat_stays_in_its_product(server, tmp_path):
    db = server.db
    navi = db.divan.create_project('Navi', repos=[str(tmp_path / 'navi')])
    other = db.divan.create_project('Other', repos=[str(tmp_path / 'other')])
    chat = asyncio.run(server.h_chat_create(None, {'project_id': navi['id']}))
    assert (chat['project_id'], chat['project_set']) == (navi['id'], 1)
    assert server.broadcast.await_args.args[0]['data']['project_id'] == navi['id']
    # Its first turn works in another product's files, as the one in the
    # report did: the computer's filing leaves it where the + put it.
    for _ in range(3):
        db.append_event(chat['id'], 'tool.use',
                        {'tool': 'Edit', 'input': {'file_path': str(tmp_path / 'other' / 'x.py')}})
    db.file_chat(chat['id'])
    assert db.get_chat(chat['id'])['project_id'] == navi['id'] != other['id']


def test_demo_machine_files_it_too(server, tmp_path):
    server.cfg.demo = True
    demo = server.db.divan.create_project('Demo', repos=[str(tmp_path / 'demo')])
    chat = asyncio.run(server.h_chat_create(None, {'project_id': demo['id']}))
    assert (chat['project_id'], chat['project_set']) == (demo['id'], 1)


def test_unknown_project_opens_no_chat(server):
    with pytest.raises(Err) as caught:
        asyncio.run(server.h_chat_create(None, {'project_id': 'nope'}))
    assert caught.value.code == 'no_project'
    assert server.db.list_chats() == []
