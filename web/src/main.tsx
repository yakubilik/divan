import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
// The design system's sheets, tokens first: the app root in index.html carries
// `dv-root dv-ambient` and `data-theme`, which is what they style.
import './styles/divan-tokens.css';
import './styles/divan-components.css';
import './styles/divan-app.css';
import { App } from './App';
import { Fallback } from './components/Fallback';
import { setBrowserLocale } from './lib/i18n';
import { useLang } from './lib/use-lang';

// The panel's copy is the English table in src/lib/i18n.ts, or the computer's
// language pack for the language chosen in Settings (or this browser's own).
// A change of language draws the panel again from the top: a few rows are
// memoised and would otherwise keep the words they were drawn in.
// System follows the browser, also when its language is changed while open.
window.addEventListener('languagechange', () => setBrowserLocale(navigator.language));

function Root() {
  const lang = useLang();
  return <App key={lang} />;
}

/** The faces the panel is set in (index.html declares them), and how long the
 *  first draw waits for them at most. Drawn before they are in, every line is
 *  laid out in a stand-in face and again in Geist a moment later, and the
 *  buttons along a line move with it; they come from this computer and are
 *  asked for before the bundle, so the wait is usually none. One that never
 *  comes is drawn without. */
const FACES = ['400 16px Geist', '500 16px Geist', '600 16px Geist', '400 12px "Geist Mono"', '500 12px "Geist Mono"'];
const FACES_MS = 1500;

function typeset(): Promise<unknown> {
  const fonts = typeof document === 'undefined' ? undefined : document.fonts;
  if (!fonts?.load) return Promise.resolve();
  return Promise.race([
    Promise.all(FACES.map((f) => fonts.load(f))).catch(() => {}),
    new Promise((done) => setTimeout(done, FACES_MS)),
  ]);
}

// Under a boundary, always: a panel that throws while drawing leaves an empty
// root behind, and an empty root on this page is a black rectangle with the
// reason in a console nobody has open.
void typeset().then(() => createRoot(document.getElementById('root')!).render(
  <StrictMode><Fallback><Root /></Fallback></StrictMode>,
));
