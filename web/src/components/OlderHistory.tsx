import { useEffect, useLayoutEffect, useRef } from 'react';
import { useLogs, type ChatLog } from '../lib/timeline';
import { t } from '../lib/i18n';
import { Button } from '../ui/divan';

/** A page is prepended above the reader, without moving the line they read. */
export function OlderHistory({ hostKey, chatId, log }: { hostKey: string; chatId: string; log: ChatLog }) {
  const controls = useRef<HTMLDivElement>(null);
  const anchor = useRef<{ el: HTMLElement; height: number; top: number } | null>(null);
  const latest = useRef(log);
  latest.current = log;
  const scrollBox = () => {
    let el = controls.current?.parentElement;
    while (el) {
      if (/auto|scroll/.test(getComputedStyle(el).overflowY)) return el;
      el = el.parentElement;
    }
    return null;
  };
  const load = () => {
    const now = latest.current;
    if (!now.truncated || now.loading || now.loadingOlder) return;
    const el = scrollBox();
    if (el) anchor.current = { el, height: el.scrollHeight, top: el.scrollTop };
    void useLogs.getState().older(hostKey, chatId);
  };
  useEffect(() => {
    const el = scrollBox();
    if (!el) return;
    let previous = el.scrollTop;
    const scroll = () => {
      // Reading on while the page is on its way moves the line that is kept:
      // the answer puts the reader where they are then, not where they were
      // when it was asked for.
      if (anchor.current?.el === el) anchor.current = { el, height: el.scrollHeight, top: el.scrollTop };
      if (el.scrollTop < previous && el.scrollTop < 80) load();
      previous = el.scrollTop;
    };
    el.addEventListener('scroll', scroll);
    return () => { el.removeEventListener('scroll', scroll); anchor.current = null; };
  }, [hostKey, chatId, log.truncated]);
  useLayoutEffect(() => {
    if (log.loadingOlder || !anchor.current) return;
    const { el, height, top } = anchor.current;
    el.scrollTop = top + el.scrollHeight - height;
    anchor.current = null;
  }, [log.loadingOlder, log.firstSeq]);
  if (!log.truncated && !log.error) return null;
  return <div ref={controls} style={{ display: 'flex', justifyContent: 'center', gap: 8 }}>
    {log.error && <Button small face="outline" disabled={log.loading || log.loadingOlder}
      onClick={() => { void useLogs.getState().open(hostKey, chatId); }} label={t('retryHistory')} />}
    {log.truncated && <Button small face="outline" onClick={load} disabled={log.loading || log.loadingOlder}
      label={t(log.loadingOlder ? 'loadingOlder' : 'loadOlder')} />}
  </div>;
}
