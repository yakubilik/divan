// The React side of the string table. It lives apart from i18n.ts so that the
// table itself imports no React: the app's tests load web modules that use `t`
// (chat-list.ts) from a tree where only the app's packages are installed.
import { useSyncExternalStore } from 'react';
import { activeLang, langSnapshot, onLang, type Lang } from './i18n';

/** Re-render when the language or its words change; returns the active language. */
export function useLang(): Lang {
  useSyncExternalStore(onLang, langSnapshot, langSnapshot);
  return activeLang();
}
