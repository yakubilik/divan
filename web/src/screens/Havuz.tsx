/** Havuz (`/havuz`): the tool pool, category by category.
 *
 *  Every tool Yakup has collected — mostly from Reels and posts he shared —
 *  with a picture, what it is for, where it fits, what it costs and whether it
 *  is actually on this machine. The chips at the top narrow the page to one
 *  group; that choice is in the address (`?g=video`), so a reload or a link
 *  lands on the same group.
 *
 *  Each card shows what the tool looks like in use — the pictures and video
 *  frames from its README and shots of its site, not just its repository
 *  card. The strip under the picture steps through them; a press on the
 *  picture opens them large, where the arrows (and ←/→) go on.
 *
 *  The data is `lib/havuz.ts`'s; the page only reads.
 */
import { useEffect, useMemo, useState } from 'react';
import { ago } from '../lib/format';
import { grouped, knownGroup, shotsOf, usePool, type PoolTool, type Shot } from '../lib/havuz';
import { t as tl } from '../lib/i18n';

const STATUS_WORD: Record<string, { word: string; cls: string }> = {
  verified: { get word() { return tl('havuzVerified'); }, cls: 'dv-hv-st--verified' },
  installed: { get word() { return tl('havuzInstalled'); }, cls: 'dv-hv-st--installed' },
  catalogued: { get word() { return tl('havuzCatalogued'); }, cls: 'dv-hv-st--catalogued' },
};

export function Havuz({ group, onGroup }: { group: string | null; onGroup: (g: string | null) => void }) {
  const load = usePool();
  const [big, setBig] = useState<{ tool: PoolTool; shots: Shot[]; at: number } | null>(null);
  const step = (d: number) => setBig((b) => (b ? { ...b, at: (b.at + d + b.shots.length) % b.shots.length } : b));
  useEffect(() => {
    if (!big) return;
    const k = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setBig(null);
      if (e.key === 'ArrowRight') step(1);
      if (e.key === 'ArrowLeft') step(-1);
    };
    addEventListener('keydown', k);
    return () => removeEventListener('keydown', k);
  }, [big]);

  const tools = load.state === 'ok' ? load.pool.tools : [];
  const groups = useMemo(() => grouped(tools), [tools]);
  const g = knownGroup(tools, group);
  const shown = g ? groups.filter((x) => x.key === g) : groups;
  const count = shown.reduce((n, x) => n + x.tools.length, 0);
  const ready = tools.filter((t) => t.status !== 'catalogued').length;

  return (
    <div style={{ flex: 1, minWidth: 0, overflowY: 'auto' }}>
      <div className="dv-page dv-page--wide" data-havuz="">
        <section style={{ marginTop: 28 }}>
          <h1 className="dv-greet">Havuz</h1>
          <p className="dv-summary" data-havuz-summary="">
            {load.state === 'ok'
              ? <><span><b>{tools.length}</b>{' '}{tl('unitTool')}</span><span><b>{groups.length}</b>{' '}{tl('havuzCategories')}</span><span><b>{ready}</b>{' '}{tl('havuzOnThisMachine')}</span></>
              : load.state === 'loading' ? <span>{tl('havuzReadingThePool')}</span> : <span>{tl('havuzNoPoolFound')}</span>}
          </p>
          {load.state === 'ok' && (
            <p className="dv-meta" style={{ margin: '8px 0 0' }}>
              {tl('havuzSnapshot', { ago: ago(load.pool.generated_at) })}{load.pool.catalog_updated ? tl('havuzCatalogUpdated', { v1: load.pool.catalog_updated }) : ''}
            </p>
          )}
        </section>

        {load.state === 'missing' && (
          <section className="dv-glass dv-hv-empty" style={{ marginTop: 32 }}>
            <p>{tl('havuzNoneOfThePaired')}{' '}<code>{tl('havuzProjectsHavuzHavuzJson')}</code>.</p>
            <p className="dv-meta">{tl('havuzMakeOneOnThe')}{' '}<code>{tl('havuzPython3ScriptsHavuzSnapshot')}</code></p>
          </section>
        )}

        {load.state === 'ok' && (
          <>
            <nav className="dv-hv-chips" aria-label={tl('havuzCategories2')} data-havuz-groups="">
              <a href="/havuz" className="dv-hv-chip" aria-current={g == null ? 'page' : undefined}
                onClick={(e) => { e.preventDefault(); onGroup(null); }}>
                {tl('allSources')}{' '}<span className="n">{tools.length}</span>
              </a>
              {groups.map((x) => (
                <a key={x.key} href={`/havuz?g=${encodeURIComponent(x.key)}`} className="dv-hv-chip"
                  data-havuz-group={x.key} aria-current={g === x.key ? 'page' : undefined}
                  onClick={(e) => { e.preventDefault(); onGroup(g === x.key ? null : x.key); }}>
                  {x.word} <span className="n">{x.tools.length}</span>
                </a>
              ))}
            </nav>

            <p className="dv-hidden" aria-live="polite" data-havuz-count={count}>{tl('havuzToolsShown', { count })}</p>

            {shown.map((x) => (
              <section key={x.key} style={{ marginTop: 36 }} aria-labelledby={`hv-${x.key}`} data-havuz-section={x.key}>
                <div className="dv-sec">
                  <h3 id={`hv-${x.key}`}>{x.word}</h3>
                  <span className="dv-meta">{x.tools.length}</span>
                </div>
                <div className="dv-hv-grid">
                  {x.tools.map((t) => (
                    <Tool key={t.id} tool={t} host={load.host}
                      onBig={(shots, at) => setBig({ tool: t, shots, at })} />
                  ))}
                </div>
              </section>
            ))}
          </>
        )}
      </div>
      {!!big && (
        <div className="dv-hv-lb" role="dialog" aria-label={tl('havuzPictures', { name: big.tool.name })} data-havuz-lightbox=""
          onClick={(e) => { if (e.target === e.currentTarget) setBig(null); }}>
          <figure>
            <img src={big.shots[big.at].src} alt={big.shots[big.at].alt} />
            <figcaption>
              <b>{big.tool.name}</b>
              <span>{big.shots[big.at].from} · {big.at + 1}/{big.shots.length}</span>
              {!!big.tool.purpose && <p>{big.tool.purpose}</p>}
            </figcaption>
          </figure>
          {big.shots.length > 1 && (
            <>
              <button type="button" className="dv-hv-lb-nav dv-hv-lb-prev" aria-label={tl('havuzPreviousPicture')} onClick={() => step(-1)}>‹</button>
              <button type="button" className="dv-hv-lb-nav dv-hv-lb-next" aria-label={tl('havuzNextPicture')} onClick={() => step(1)}>›</button>
            </>
          )}
          <button type="button" className="dv-hv-lb-close" aria-label={tl('divanClose')} onClick={() => setBig(null)}>×</button>
        </div>
      )}
    </div>
  );
}

function Tool({ tool: t, host, onBig }: {
  tool: PoolTool; host: string; onBig: (shots: Shot[], at: number) => void;
}) {
  const [more, setMore] = useState(false);
  const [broken, setBroken] = useState<string[]>([]);
  const shots = useMemo(() => shotsOf(host, t), [host, t]).filter((x) => !broken.includes(x.src));
  const [at, setAt] = useState(0);
  const cur = shots[Math.min(at, shots.length - 1)];
  const src = cur?.src ?? '';
  const st = STATUS_WORD[t.status] ?? STATUS_WORD.catalogued;
  const link = t.canonical || t.shared?.[0]?.link;
  return (
    <article className="dv-glass dv-hv-card" data-havuz-tool={t.id} data-status={t.status}>
      <button type="button" className="dv-hv-pic" disabled={!src}
        aria-label={src ? tl('havuzOpenThePicturesOf', { name: t.name }) : undefined}
        onClick={() => src && onBig(shots, Math.min(at, shots.length - 1))}>
        {src
          ? <img src={src} alt={cur.alt} loading="lazy" onError={() => setBroken((b) => [...b, src])} />
          : <span className="dv-hv-ph" data-group={t.group} aria-hidden="true"><b>{t.name}</b><i>{t.group}</i></span>}
        {!!cur && <span className="dv-hv-from">{cur.from}{shots.length > 1 ? ` · ${at + 1}/${shots.length}` : ''}</span>}
      </button>
      {shots.length > 1 && (
        <div className="dv-hv-strip" role="tablist" aria-label={tl('havuzPicturesOf', { name: t.name })} data-havuz-strip="">
          {shots.map((x, i) => (
            <button key={x.src} type="button" role="tab" aria-selected={i === at} aria-label={`${x.from} ${i + 1}`}
              onClick={() => setAt(i)} onMouseEnter={() => setAt(i)}>
              <img src={x.src} alt="" loading="lazy" onError={() => setBroken((b) => [...b, x.src])} />
            </button>
          ))}
        </div>
      )}
      <div className="dv-hv-body">
        <div className="dv-hv-head">
          <h4>{t.name}</h4>
          <span className={`dv-status ${st.cls}`} title={t.status_label}><i />{st.word}</span>
        </div>
        {!!t.purpose && <p className="dv-hv-purpose">{t.purpose}</p>}
        {!!t.project_fit && <p className="dv-hv-fit"><span>{tl('havuzFits')}</span>{t.project_fit}</p>}
        <dl className="dv-hv-meta">
          {!!t.priority && <><dt>{tl('havuzPriority')}</dt><dd data-priority={t.priority}>{t.priority}</dd></>}
          {!!t.cost_license && <><dt>{tl('usageCost')}</dt><dd>{t.cost_license}</dd></>}
          {!!t.platform && more && <><dt>{tl('havuzPlatform')}</dt><dd>{t.platform}</dd></>}
        </dl>
        {more && (
          <div className="dv-hv-more">
            {!!t.use && <p><span>{tl('havuzUse')}</span>{t.use}</p>}
            {!!t.setup && <p><span>{tl('havuzSetup')}</span>{t.setup}</p>}
            {!!t.cautions && <p><span>{tl('havuzCareful')}</span>{t.cautions}</p>}
            {!!t.status_label && <p><span>{tl('havuzHere')}</span>{t.status_label}</p>}
            {!!t.shared?.length && (
              <p><span>{tl('havuzShared')}</span>
                {t.shared.map((s, i) => (
                  <a key={i} href={s.link} target="_blank" rel="noopener noreferrer">{s.on ?? tl('havuzLink')}{i < t.shared!.length - 1 ? ', ' : ''}</a>
                ))}
              </p>
            )}
          </div>
        )}
        <div className="dv-hv-foot">
          <button type="button" className="dv-btn dv-btn--ghost dv-hit" aria-expanded={more}
            onClick={() => setMore(!more)}>{more ? tl('havuzLess') : tl('havuzMore')}</button>
          {!!link && (
            <a className="dv-btn dv-btn--ghost dv-hit" href={link} target="_blank" rel="noopener noreferrer"
              data-havuz-link="">{tl('havuzSource')}</a>
          )}
        </div>
      </div>
    </article>
  );
}
