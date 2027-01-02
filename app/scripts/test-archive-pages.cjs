/** The archive comes a page at a time (29 Nov 2026).
 *
 *  At 1001 archived chats the whole list was 1.4 MB on every connect and the
 *  phone stopped reading it part way. Now `chat.list` brings every chat in the
 *  list and the newest ten archived ones, and scrolling the archive to its end
 *  asks `chat.archived` for the next ten, older than the oldest in hand.
 *
 *  Run: node scripts/test-archive-pages.cjs
 */
const path = require('path');
require('./render-chat.cjs');

const root = path.join(__dirname, '..');
const { useStore } = require(path.join(root, 'src/store.ts'));
const { ARCHIVE_PAGE } = require(path.join(root, 'src/store-chats.ts'));
const { client } = require(path.join(root, 'src/ws.ts'));

const now = 2_000_000_000;
const chat = (id, archived, age) => ({ id, title: id, archived, pinned: 0, status: 'idle', provider: 'claude',
  model: 'opus', cwd: '/tmp', created_at: now - age, updated_at: now - age });
const current = [chat('live1', 0, 10), chat('live2', 0, 20)];
const archive = Array.from({ length: 25 }, (_, i) => chat(`a${i}`, 1, 100 + i));   // a0 is the newest

const calls = [];
client.call = async (type, data) => {
  calls.push({ type, data });
  if (type === 'chat.list') {
    const n = data.archived_limit ?? archive.length;
    return { chats: [...current, ...archive.slice(0, n)], groups: [], people: { names: [], me: null } };
  }
  if (type === 'chat.archived') {
    const older = archive.filter((c) => data.before == null || c.updated_at < data.before);
    return { chats: older.slice(0, data.limit), more: older.length > data.limit };
  }
  return {};
};

const checks = [];
(async () => {
  useStore.setState({ conn: 'online' });
  const st = () => useStore.getState();
  const archivedIds = () => Object.values(st().chats).filter((c) => c.archived).map((c) => c.id).sort();

  await st().refresh();
  const asked = calls.find((c) => c.type === 'chat.list').data;
  checks.push(['the list asks for one page of the archive', asked.include_archived === true && asked.archived_limit === ARCHIVE_PAGE]);
  checks.push(['every chat in the list is in hand', !!st().chats.live1 && !!st().chats.live2]);
  checks.push(['the newest ten archived ones are in hand', archivedIds().length === 10 && !!st().chats.a0 && !st().chats.a10]);
  checks.push(['more is known to be there', st().archiveMore === true]);

  await st().loadMoreArchived();
  const page = calls.filter((c) => c.type === 'chat.archived');
  checks.push(['the next page is asked from the oldest in hand', page.length === 1 && page[0].data.before === archive[9].updated_at
    && page[0].data.limit === ARCHIVE_PAGE]);
  checks.push(['twenty archived chats after one scroll', archivedIds().length === 20 && !!st().chats.a19]);

  await st().loadMoreArchived();
  checks.push(['all of them after the last page', archivedIds().length === 25 && st().archiveMore === false]);
  const n = calls.length;
  await st().loadMoreArchived();
  checks.push(['nothing more is asked once the end is reached', calls.length === n]);
  checks.push(['the list itself was never lost', !!st().chats.live1 && !!st().chats.live2]);

  let bad = 0;
  for (const [name, ok] of checks) { console.log(`${ok ? 'ok  ' : 'FAIL'} ${name}`); if (!ok) bad++; }
  console.log(bad ? `${bad} failed` : `all ${checks.length} passed`);
  process.exit(bad ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(1); });
