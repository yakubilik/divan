/** Every headless browser launched by a panel or app script must pass
 *  `--use-mock-keychain`. Without it, Chromium and Brave on macOS open a
 *  system Keychain password prompt for every fresh temporary profile, popping
 *  dialogs over whoever is using the computer while background tests run. */
import { readdirSync, readFileSync } from 'node:fs';
import { dirname, join, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');
const dirs = [
  { dir: join(root, 'web', 'scripts'), ext: '.mjs' },
  { dir: join(root, 'app', 'scripts'), ext: '.cjs' },
];
const launchesHeadless = (src) =>
  /\b(?:spawn|execFileSync|execFile)\b/.test(src) && /['"]--headless(?:=new)?['"]/.test(src);

const missing = [];
let checked = 0;

for (const { dir, ext } of dirs) {
  for (const name of readdirSync(dir).sort()) {
    if (!name.endsWith(ext)) continue;
    const file = join(dir, name);
    const src = readFileSync(file, 'utf8');
    if (!launchesHeadless(src)) continue;
    checked += 1;
    if (!src.includes("'--use-mock-keychain'") && !src.includes('"--use-mock-keychain"')) {
      missing.push(relative(root, file));
    }
  }
}

if (checked === 0) {
  console.error('  x   expected to find headless browser scripts, found 0');
  process.exit(1);
}
if (missing.length > 0) {
  for (const file of missing) console.error(`  x   ${file}: launches headless browser without --use-mock-keychain`);
  process.exit(1);
}
console.log(`  ok  all ${checked} headless browser scripts pass --use-mock-keychain`);
