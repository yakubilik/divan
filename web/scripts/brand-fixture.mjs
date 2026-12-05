/** The example brand pack (docs/examples/brand) as the daemon's `brand.get`
 *  hands it over: fonts, icons and logo inline as data URIs, a file named
 *  twice sent once. Used by test-brand-pack.mjs, test-brand-pack-ui.mjs and
 *  shot-brand-pack.mjs; daemon/tests/test_brand.py holds the daemon to the
 *  same shape. */
import { readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const repo = resolve(dirname(fileURLToPath(import.meta.url)), '..', '..');

/** The example pack as `brand.get` hands it over. */
export function exampleAnswer() {
  const dir = join(repo, 'docs', 'examples', 'brand');
  const manifest = JSON.parse(readFileSync(join(dir, 'brand.json'), 'utf8'));
  const mime = { ttf: 'font/ttf', otf: 'font/otf', woff2: 'font/woff2', svg: 'image/svg+xml', png: 'image/png' };
  const assets = {};
  const seen = {};
  const ref = (kind, name, rel) => {
    if (seen[rel]) return seen[rel];
    const r = `${kind}:${name}`;
    assets[r] = `data:${mime[rel.split('.').pop()]};base64,${readFileSync(join(dir, rel)).toString('base64')}`;
    seen[rel] = r;
    return r;
  };
  const brand = { name: manifest.name, short_name: manifest.short_name, tagline: manifest.tagline, tokens: manifest.tokens,
    fonts: {}, icons: {}, logo: {} };
  for (const [role, ws] of Object.entries(manifest.fonts)) {
    brand.fonts[role] = Object.fromEntries(Object.entries(ws).map(([w, rel]) => [w, ref('font', `${role}-${w}`, rel)]));
  }
  for (const [n, rel] of Object.entries(manifest.icons)) brand.icons[n] = ref('icon', n, rel);
  for (const [n, rel] of Object.entries(manifest.logo)) brand.logo[n] = ref('logo', n, rel);
  return { version: 'example0000000000', brand, assets };
}
