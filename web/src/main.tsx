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

// Under a boundary, always: a panel that throws while drawing leaves an empty
// root behind, and an empty root on this page is a black rectangle with the
// reason in a console nobody has open.
createRoot(document.getElementById('root')!).render(
  <StrictMode><Fallback><Root /></Fallback></StrictMode>,
);
