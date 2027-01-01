// What the phone's native side is told about the Action button's recordings:
// the computer in use, this phone's token for it, the choices a new chat opens
// on, and the words its Live Activity shows. The daemon picks the agent.
import { freshAccount, freshChat, type FreshDeps } from './fresh-chat';
import { t } from './i18n';
import type { HostConfig } from './protocol';

/** As JSON, for the keychain; null with no computer paired. */
export function voiceNoteTarget(s: Pick<FreshDeps, 'defaults' | 'accounts' | 'catalog'> & { host: HostConfig | null }): string | null {
  const h = s.host;
  if (!h) return null;
  const { provider, model, effort, account_id } = freshChat({
    defaults: s.defaults, catalog: s.catalog, cwd: '', account: freshAccount(s.defaults, s.accounts), agent: null });
  return JSON.stringify({
    host: h.host, port: h.port, token: h.token, link: h.link ?? undefined,
    chat: { provider, model, effort, account_id },
    labels: { recording: t('noteRecording'), sending: t('noteSending'), sent: t('noteSent'), kept: t('noteKept') },
  });
}
