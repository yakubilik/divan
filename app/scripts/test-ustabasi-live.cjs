/** The live check of the wall (`ustabasi-live.cjs`) starts and draws a queue.
 *
 *  It is meant to be run against the queue on this computer, so here it is
 *  given a queue of its own instead: a fresh state folder with one ticket filed
 *  through ustabasi's own CLI, and a Divan home of its own, so that neither the
 *  real queue nor the running daemon is read. What it prints is the wall the
 *  phone would draw from that queue, and its own checks of it.
 *
 *  Needs the daemon's Python (PY) for the snapshot, as the socket fixtures do.
 */
const assert = require('node:assert/strict');
const { execFileSync, spawnSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const repo = path.join(__dirname, '..', '..');
const py = require('./ws-live-kit.cjs').python();
assert(py, 'Set PY to the daemon Python');

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'divan-ustabasi-live-'));
try {
  const env = {
    ...process.env,
    DIVAN_HOME: path.join(tmp, 'home'),
    USTABASI_STATE_DIR: path.join(tmp, 'state'),
    USTABASI_CONFIG: path.join(tmp, 'config.json'),
    DIVAN_PYTHON: py,
    GIT_AUTHOR_NAME: 't', GIT_AUTHOR_EMAIL: 't@example.com',
    GIT_COMMITTER_NAME: 't', GIT_COMMITTER_EMAIL: 't@example.com',
  };
  fs.mkdirSync(env.DIVAN_HOME);
  const toy = path.join(tmp, 'toy');
  fs.mkdirSync(toy);
  execFileSync('git', ['init', '-q', '-b', 'main'], { cwd: toy, env });
  execFileSync('git', ['commit', '-q', '--allow-empty', '-m', 'init'], { cwd: toy, env });
  const spec = path.join(tmp, 'ticket.json');
  fs.writeFileSync(spec, JSON.stringify({
    title: 'Export the client list', repo: toy, base_branch: 'main',
    card: { goal: 'a CSV of the clients', done_criteria: ['the file opens'], verify_cmd: 'true' },
  }));
  execFileSync('sh', [path.join(repo, 'ustabasi', 'bin', 'ustabasi'), 'add', '--json', spec], { env, encoding: 'utf8' });

  const run = spawnSync(process.execPath, [path.join(__dirname, 'ustabasi-live.cjs')],
    { env, encoding: 'utf8', timeout: require('./ws-live-kit.cjs').DAEMON_START_MS });
  const out = `${run.stdout}${run.stderr}`;
  assert.equal(run.status, 0, out);
  assert.match(out, /the queue on this machine: 1 tickets/, out);
  assert.match(out, /#\s*1\s+\S.*Export the client list/, 'the ticket is on the wall, with its state in a word');
  assert.match(out, /all good/, out);
  console.log('PASS the live check of the wall starts, reads a queue and draws it');
} finally {
  fs.rmSync(tmp, { recursive: true, force: true });
}
