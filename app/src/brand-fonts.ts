/** The brand pack's typefaces, registered with the phone (brand.ts).
 *
 *  A font arrives inside `brand.get` as a data URI; expo-font loads files, so
 *  each one is written into the cache directory first. Until a family has
 *  loaded, `family()` (theme.ts) keeps drawing Geist. */
import * as Font from 'expo-font';
import { Directory, File, Paths } from 'expo-file-system';
import { loadBrandFonts, onBrand, type FontLoader } from './brand';

const loader: FontLoader = {
  write: (name, bytes, ext) => {
    const dir = new Directory(Paths.cache, 'brand-fonts');
    if (!dir.exists) dir.create({ intermediates: true, idempotent: true });
    const f = new File(dir, `${name}.${ext}`);
    if (f.exists) f.delete();
    f.create();
    f.write(bytes);
    return f.uri;
  },
  load: (families) => Font.loadAsync(families),
};

/** Load the brand's fonts now and whenever the brand changes; returns the unsubscribe. */
export function followBrandFonts(): () => void {
  const run = () => { void loadBrandFonts(loader).catch(() => {}); };
  run();
  return onBrand(run);
}
