/** The board, which is Plane (plane.so) on another computer — drawn here, in
 *  the page, as the Dashboard's own face.
 *
 *  Plane does not come into the page directly: it refuses to be framed, and its
 *  sign-in cookie would not travel into a frame from another host. So the
 *  computer that has it serves it through its own gateway (the daemon's
 *  `plane_gateway.py`, on its port + 1): same site as this page, framable by
 *  this page and nobody else, and on the tunnel only with a pass this page
 *  fetches first (`planePass`). The phone shows the same page in a web view
 *  (`app/src/components/plane.tsx`).
 */
import { useEffect, useState } from 'react';
import { planePass } from '../lib/actions';
import { t } from '../lib/i18n';
import { hostName, useFleet } from '../lib/fleet';
import { dialable } from '../lib/ws';
import { planeOf, useDivanStore } from '../lib/divan';
import { Button, EmptyState } from '../ui/divan';
import { P } from '../ui/kit';

/** The first computer whose products have a board, and one of its links. */
function usePlaneOf(): { key: string | null; link: string } {
  const order = useFleet((s) => s.order);
  // One string, so the store's own comparison is enough to keep it still.
  const found = useDivanStore((s) => {
    for (const key of order) {
      const p = (s.snaps[key]?.snapshot?.projects ?? []).find((x) => !!x.plane);
      if (p) return `${key}\n${p.plane}`;
    }
    return '';
  });
  if (!found) return { key: null, link: '' };
  const [key, link] = found.split('\n');
  return { key, link };
}

/** The workspace's own page, from any product's link: `<base>/<ws>/projects/`. */
function workspaceOf(url: string): string {
  const m = url.match(/^(https?:\/\/[^/]+\/[^/]+\/)/);
  return m ? `${m[1]}projects/` : url;
}

type Gate = { base: string; upstream: string; ticket?: string; ticket_param?: string; forward?: boolean } | { error: string } | null;

/** Plane in a frame. `url` is a page of Plane at its own address (what the
 *  snapshot carries); without one, the workspace's project list.
 *
 *  `hostKey` names the one computer whose board this is — the Board page gives
 *  the computer picked in the panel — and then nothing is read off any other:
 *  a computer with no Plane says so, rather than showing a neighbour's. */
export function PlaneFrame({ url, hostKey, fill }: { url?: string; hostKey?: string | null; fill?: boolean }) {
  const found = usePlaneOf();
  // One string again, for the same reason as in `usePlaneOf`.
  const own = useDivanStore((s) => {
    if (!hostKey) return '';
    const o = planeOf(s.snaps, hostKey);
    return `${o.heard ? 1 : 0}\n${o.link}`;
  });
  const name = useFleet((s) => (hostKey && s.hosts[hostKey] ? hostName(s.hosts[hostKey]) : ''));
  // Tried and not answering, which is not the same as not asked yet: a row
  // this page cannot dial itself is offline only until the directory's takes
  // its place. Kept through the redials that follow a failure, or the page
  // would blink between this and nothing for as long as the computer is away.
  const status = useFleet((s) => {
    const slot = hostKey ? s.hosts[hostKey] : null;
    if (!slot) return '';
    return !slot.cfg.via && !dialable(slot.cfg.host) ? 'idle' : slot.status;
  });
  const failed = status === 'offline' || status === 'unauthorized';
  const [away, setAway] = useState(failed);
  if (failed && !away) setAway(true);
  if ((status === 'online' || status === 'idle') && away) setAway(false);
  const key = hostKey ?? found.key;
  const peer = useFleet((s) => !!(key && s.hosts[key]?.cfg.via));
  const any = hostKey ? own.slice(2) : found.link;
  const page = url || (any ? workspaceOf(any) : '');
  const [gate, setGate] = useState<Gate>(null);
  const [opened] = useState(() => Date.now().toString(36));
  // Asked again once there is a page to show: the ticket in the answer lives
  // two minutes, and a computer can take longer than that to say which page.
  const hasPage = !!page;
  useEffect(() => {
    if (!key) return;
    let alive = true;
    setGate(null);
    planePass(key).then((g) => { if (alive) setGate(g); },
      (e) => { if (alive) setGate({ error: String(e?.message ?? e) }); });
    return () => { alive = false; };
  }, [key, hasPage]);

  // Nothing heard from any computer yet is not "no board".
  const anyHeard = useDivanStore((s) => Object.values(s.snaps).some((x) => !!x?.snapshot));
  const heard = hostKey ? own.startsWith('1') : anyHeard;
  if (!page && !heard && away) {
    return (
      <EmptyState title={`No answer from ${name || 'that computer'}`}
        body="Its board shows here once this panel can reach it." />
    );
  }
  if (!page && !heard) return <div style={{ flex: 1 }} data-plane="loading" />;
  if (!page) {
    return (
      <EmptyState title={name ? `No board on ${name}` : 'No board yet'}
        body="This computer has no Plane. Add a [plane] url and workspace to its config.toml." />
    );
  }
  if (key && !gate) return <div style={{ flex: 1 }} data-plane="loading" />;
  // No computer to serve it through, or one that cannot here: Plane in a tab.
  if (!key || !gate || 'error' in gate || !gate.base || gate.forward === false) {
    // A peer's loopback address names the browser's own computer if opened in
    // a tab. Without forwarding there is no usable address to offer here.
    if (peer && /^https?:\/\/(?:localhost|[^/]+\.localhost|127(?:\.\d+){3}|\[::1\]|0\.0\.0\.0)(?=[:/]|$)/i.test(page)) {
      return <EmptyState title={t('planeUnavailable')} body={t('planePeerLocalOnly')} />;
    }
    return (
      <EmptyState title="The board is in Plane"
        body={gate && 'error' in gate ? gate.error : 'It cannot be shown from this address. It opens in a tab of its own.'}
        actions={<Button label="Open in Plane" icon={P.external}
          onClick={() => { window.open(page, '_blank', 'noopener'); }} />}
        foot={page} />
    );
  }
  const served = gate.upstream && page.startsWith(gate.upstream) ? gate.base + page.slice(gate.upstream.length) : page;
  // A fresh address each time the board is opened: Plane's pages say nothing
  // about caching, so a browser may keep one for days and never ask again —
  // and a page kept from before a Plane patch (ops/plane) is the old Plane.
  // The ticket lets this frame in: the gateway trades it for a pass of its
  // own and sends the frame on to the same address without it.
  const ticket = gate.ticket && served.startsWith(gate.base) ? `&${gate.ticket_param === 'divan_peer_pass' ? 'divan_peer_pass' : 'divan_pass'}=${encodeURIComponent(gate.ticket)}` : '';
  const src = `${served}${served.includes('?') ? '&' : '?'}divan=${opened}${ticket}`;
  return (
    <iframe
      data-plane="" title="Board" src={src}
      allow="clipboard-read; clipboard-write; fullscreen"
      style={{
        border: 0, width: '100%', display: 'block', background: 'var(--surface, transparent)',
        ...(fill ? { flex: 1, minHeight: 0, height: '100%' } : { height: 'calc(100vh - 170px)', borderRadius: 12 }),
      }} />
  );
}

/** A product's board tab. */
export function PlaneBoard({ url }: { url: string }) {
  return <PlaneFrame url={url} />;
}
