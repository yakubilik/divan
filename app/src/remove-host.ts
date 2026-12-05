import { alert } from './components/overlay';
import type { Key } from './i18n';

type Words = (key: Key, params?: Record<string, string | number>) => string;

/** A failed revocation keeps the pairing until the person chooses what happens next. */
export async function removeWithFeedback(id: string, name: string,
  remove: (id: string, localOnly?: boolean) => Promise<void>, done: () => void, T: Words,
  localOnly = false): Promise<void> {
  try { await remove(id, localOnly); }
  catch {
    alert(T('removeHostFailed'), T('removeHostFailedBody', { name }), [
      { text: T('cancel'), style: 'cancel' },
      { text: T('tryAgain'), onPress: () => { void removeWithFeedback(id, name, remove, done, T); } },
      { text: T('forgetLocal'), style: 'destructive', onPress: () => {
        void removeWithFeedback(id, name, remove, done, T, true);
      } },
    ]);
    return;
  }
  done();
}
