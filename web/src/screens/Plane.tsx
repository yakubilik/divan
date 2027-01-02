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
import { httpBoardUrl, planeOf, useDivanStore } from '../lib/divan';
import { Button, EmptyState } from '../ui/divan';
import { P } from '../ui/kit';

/** The first computer whose products have a board, and one of its links. */
function usePlaneOf(): { key: string | null; link: string } {
  const order = useFleet((s) => s.order);
  // One string, so the store's own comparison is enough to keep it still.
  const found = useDivanStore((s) => {
    for (const key of order) {
      const link = (s.snaps[key]?.snapshot?.projects ?? []).map((x) => httpBoardUrl(x.plane)).find((u) => !!u);
      if (link) return `${key}\n${link}`;
    }
    return '';
  });
  if (!found) return { key: null, link: '' };
  const [key, link] = found.split('\n');
  return { key, link };
}

/** The workspace's own page, from any product's link: `<base>/<ws>/projects/`. */
function workspaceOf(url: string): string {
  const safe = httpBoardUrl(url);
  if (!safe) return '';
  const m = safe.match(/^(https?:\/\/[^/]+\/[^/]+\/)/);
  return m ? `${m[1]}projects/` : safe;
}

type GatePass = { base: string; upstream: string; ticket?: string; ticket_param?: string; forward?: boolean };
type Gate = GatePass | { error: string } | null;

function parsedHttpUrl(raw: string | null | undefined): URL | null {
  const safe = httpBoardUrl(raw);
  if (!safe) return null;
  try { return new URL(safe); } catch { return null; }
}

function underPath(pathname: string, prefixPath: string): string | null {
  const clean = prefixPath.replace(/\/+$/, '');
  if (!clean) return pathname || '/';
  if (pathname === clean) return '/';
  if (pathname.startsWith(`${clean}/`)) return pathname.slice(clean.length);
  return null;
}

/** Rewrite a Plane page onto its gateway origin and attach its ticket only
 *  when the resulting address belongs to `gate.base`'s exact origin. */
export function frameBoardUrl(page: string, gate: GatePass, opened: string): string {
  const p = parsedHttpUrl(page);
  const b = parsedHttpUrl(gate.base);
  if (!p || !b) return '';
  let target: URL | null = null;
  const u = parsedHttpUrl(gate.upstream);
  if (u && p.origin === u.origin) {
    const rest = underPath(p.pathname, u.pathname);
    if (rest !== null) {
      const basePrefix = b.pathname.replace(/\/+$/, '');
      target = new URL(b.origin);
      target.pathname = `${basePrefix}${rest}`;
      target.search = p.search;
      target.hash = p.hash;
    }
  } else if (p.origin === b.origin && underPath(p.pathname, b.pathname) !== null) {
    target = new URL(p.href);
  }
  if (!target || target.origin !== b.origin || target.username || target.password) return '';
  const sep = target.search ? '&' : '?';
  const param = gate.ticket_param === 'divan_peer_pass' ? 'divan_peer_pass' : 'divan_pass';
  const ticketPart = gate.ticket ? `&${param}=${encodeURIComponent(gate.ticket)}` : '';
  const built = `${target.origin}${target.pathname}${target.search}${sep}divan=${encodeURIComponent(opened)}${ticketPart}${target.hash}`;
  const checked = parsedHttpUrl(built);
  return checked && checked.origin === b.origin ? built : '';
}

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
  const multi = useFleet((s) => s.order.length > 1);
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
  const page = httpBoardUrl(url) || (any ? workspaceOf(any) : '');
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
      <EmptyState title={t('planeNoAnswerFrom', { v1: name || t('screenThatComputer') })}
        body={t('planeItsBoardShowsHere')} />
    );
  }
  if (!page && !heard) return <div style={{ flex: 1 }} data-plane="loading" />;
  if (!page) {
    return (
      <EmptyState title={name && (fill || multi) ? t('planeNoBoardOn', { name }) : t('planeNoBoardYet')}
        body={t('planeThisComputerHasNo')} />
    );
  }
  if (key && !gate) return <div style={{ flex: 1 }} data-plane="loading" />;
  // A fresh address each time the board is opened: Plane's pages say nothing
  // about caching, so a browser may keep one for days and never ask again —
  // and a page kept from before a Plane patch (ops/plane) is the old Plane.
  // The ticket lets this frame in: the gateway trades it for a pass of its
  // own and sends the frame on to the same address without it.
  const src = key && gate && !('error' in gate) && gate.base && gate.forward !== false
    ? frameBoardUrl(page, gate, opened) : '';
  // No computer to serve it through, or a page outside this gateway's origin: Plane in a tab.
  if (!src) {
    // A peer's loopback address names the browser's own computer if opened in
    // a tab. Without forwarding there is no usable address to offer here.
    if (peer && /^https?:\/\/(?:localhost|[^/]+\.localhost|127(?:\.\d+){3}|\[::1\]|0\.0\.0\.0)(?=[:/]|$)/i.test(page)) {
      return <EmptyState title={t('planeUnavailable')} body={t('planePeerLocalOnly')} />;
    }
    const safePage = httpBoardUrl(page);
    if (!safePage) {
      return <EmptyState title={t('planeUnavailable')} body={t('planeItCannotBeShown')} />;
    }
    return (
      <EmptyState title={t('planeTheBoardIsIn')}
        body={gate && 'error' in gate ? gate.error : t('planeItCannotBeShown')}
        actions={<Button label={t('planeOpenInPlane')} icon={P.external}
          onClick={() => { window.open(safePage, '_blank', 'noopener'); }} />}
        foot={safePage} />
    );
  }
  return (
    <iframe
      data-plane="" title={t('shellBoard')} src={src}
      allow="clipboard-read; clipboard-write; fullscreen"
      style={{
        border: 0, width: '100%', display: 'block', background: 'var(--surface, transparent)',
        ...(fill ? { flex: 1, minHeight: 0, height: '100%' } : { height: 'calc(100vh - 170px)', borderRadius: 12 }),
      }} />
  );
}

/** A product's board tab. */
export function PlaneBoard({ url, hostKey }: { url: string; hostKey?: string | null }) {
  return <PlaneFrame url={url} hostKey={hostKey} />;
}
