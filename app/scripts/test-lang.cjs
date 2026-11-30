/** The phone's language packs when it talks to more than one computer.
 *
 *  `lang.get` is asked on every connect (src/store.ts). A computer without a
 *  pack answers with none, and that answer used to replace the packs another
 *  computer had given: the call's Turkish lines and EMA's lexicon were gone,
 *  on screen and in the file kept for the next launch, until the phone went
 *  back to the computer that had them. An empty answer now keeps them; a pack
 *  still replaces a pack.
 *
 *  Run: node scripts/test-lang.cjs  (npm test runs it on its own). No real
 *  pack is needed: the packs here are made up.
 */
const { transform } = require('sucrase');
const fs = require('fs');
const path = require('path');

const root = path.join(__dirname, '..');
if (!require.extensions['.ts']) {
  require.extensions['.ts'] = (mod, filename) => mod._compile(transform(fs.readFileSync(filename, 'utf8'),
    { transforms: ['typescript', 'imports'], filePath: filename }).code, filename);
}
const L = require(path.join(root, 'src/lang.ts'));

const checks = [];
const check = (name, ok) => checks.push([name, !!ok]);

(async () => {
  let kept = null;
  await L.keepPacksIn({ read: async () => null, write: (text) => { kept = text; } });
  L.resetPacks({});

  const first = { 'app/call': { greeting: 'G1' }, 'app/tts': { words: 1 } };
  L.setPacks('tr', first);
  check('the computer with a pack: its packs are installed and kept', L.pack('tr', 'app/call')?.greeting === 'G1'
    && JSON.parse(kept).tr['app/call'].greeting === 'G1');

  let changes = 0;
  const off = L.onPacks(() => { changes += 1; });
  for (const empty of [{}, null, undefined]) L.setPacks('tr', empty);
  check('the computer without one (packs: {}, or no answer): the packs stay, in memory and in the kept file',
    L.hasLang('tr') && L.pack('tr', 'app/call')?.greeting === 'G1' && JSON.parse(kept).tr['app/call'].greeting === 'G1');
  check('…and nothing is told to re-render for it', changes === 0);

  L.setPacks('tr', { 'app/call': { greeting: 'G2' } });
  check('a newer pack replaces the old one, pack by pack: one the answer does not carry is kept',
    L.pack('tr', 'app/call')?.greeting === 'G2' && L.pack('tr', 'app/tts')?.words === 1 && changes === 1);
  off();

  L.resetPacks({});
  L.setPacks('tr', {});
  check('a phone that never had a pack stays without one (English)', !L.hasLang('tr'));

  const bad = checks.filter(([, ok]) => !ok);
  for (const [name, ok] of checks) console.log(`${ok ? 'PASS' : 'FAIL'}  ${name}`);
  console.log(`\n${checks.length - bad.length}/${checks.length} passed`);
  process.exit(bad.length ? 1 : 0);
})();
