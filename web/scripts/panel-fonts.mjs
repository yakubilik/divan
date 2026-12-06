/** The panel's own typefaces, for a page a check builds for itself.
 *
 *  The panel declares Geist and Geist Mono in `index.html`, over the files in
 *  `public/fonts/` the daemon serves beside it. A harness page that is not
 *  `index.html` — one opened from disk, or one a check serves itself — has
 *  neither the rules nor the files, and would be set in whatever the browser
 *  has instead: other widths, other line breaks, other pictures than the
 *  panel's (the design sheet used to fetch them from a font server for every
 *  page, harnesses included).
 *
 *  `panelFonts()` is the same rules as a `<style>` for such a page's head, read
 *  out of `index.html` so there is one list of them, with each file written
 *  into its rule: nothing to copy next to the page and nothing for the check's
 *  own server to answer. */
import { readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const web = resolve(dirname(fileURLToPath(import.meta.url)), '..');

export function panelFonts() {
  const rules = readFileSync(join(web, 'index.html'), 'utf8').match(/@font-face \{[^}]*\}/g) ?? [];
  return `<style>${rules.map((r) => r.replace(/url\(\/fonts\/([\w-]+\.ttf)\)/, (_, file) =>
    `url(data:font/ttf;base64,${readFileSync(join(web, 'public', 'fonts', file)).toString('base64')})`)).join('\n')}</style>`;
}
