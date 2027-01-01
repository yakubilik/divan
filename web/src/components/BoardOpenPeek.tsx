/** One of what a product is waiting on, open over the board, as an item is
 *  (`BoardPeek.tsx`): its line and what is needed, the thread under it with a
 *  box to say something, and its state, whose it is and what it is about beside
 *  them.
 *
 *  The board's snapshot carries only the line, the state and whose it is. The
 *  words and the thread are read from the computer the board lives on
 *  (`divan.project.open`), and only there can they be changed: through a
 *  person's own computer the read is refused, and this shows what the board has,
 *  with nothing to press. */
import { useEffect, useMemo, useRef, useState } from 'react';
import { MAX_COMMENT, type ActivityRow } from '../lib/board';
import { commentOpenItem, openItems, setOpenItem } from '../lib/actions';
import { errText, t } from '../lib/i18n';
import type { BoardSnapshot, DivanOpenItem } from '../lib/protocol';
import { T } from '../lib/theme';
import { Monogram } from '../ui/divan';
import { Chip } from './BoardCreate';
import { LINE, Line } from './BoardMarks';
import { Activity, CommentBox, Property, Said, Tool, usePeekFocus } from './BoardPeek';
import { openStateName } from './BoardPlan';

const STATES = ['blocked', 'waiting', 'todo', 'done'] as const;
const MARK: Record<string, string> = { blocked: LINE.blocked, done: LINE.check };
const Mark = ({ state }: { state: string }) => <Line path={MARK[state] ?? LINE.flag} />;

export function BoardOpenPeek({ hostKey, id, board, covered, onClose }: {
  hostKey: string; id: string; board: BoardSnapshot; covered: boolean; onClose: () => void;
}) {
  const seen = (board.open_items ?? []).find((o) => o.id === id) ?? null;
  const [full, setFull] = useState<DivanOpenItem | null>(null);
  /** The computer the board lives on answered: it may be written to. */
  const [mine, setMine] = useState(false);
  const [refused, setRefused] = useState('');
  const projectId = seen?.project_id ?? full?.project_id ?? '';
  const project = board.projects.find((p) => p.id === projectId);
  const sent = useRef(false);

  const take = (list: DivanOpenItem[]) => setFull(list.find((o) => o.id === id) ?? null);
  // Read again whenever the board moves (its `rev`): a state set or a comment
  // added from anywhere else is then on this page too, rather than the copy
  // read when it was opened.
  useEffect(() => {
    if (!projectId) return;
    let gone = false;
    openItems(hostKey, projectId).then((r) => { if (!gone) { take(r.open_items); setMine(board.you.admin); } }, () => {});
    return () => { gone = true; };
  }, [hostKey, projectId, id, board.rev]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (covered) return undefined;
    const esc = (e: KeyboardEvent) => { if (e.key === 'Escape' && !e.defaultPrevented && !e.isComposing) onClose(); };
    window.addEventListener('keydown', esc);
    return () => window.removeEventListener('keydown', esc);
  }, [covered, onClose]);

  const write = async (run: () => Promise<{ open_items: DivanOpenItem[] }>) => {
    setRefused('');
    try { take((await run()).open_items); } catch (e: any) { setRefused(errText(e?.code, e?.message)); throw e; }
  };
  const item = full ?? seen;
  const { panel, body: scroll } = usePeekFocus(!!item);
  const state = item?.state ?? 'todo';
  const owner = item?.owner ?? '';
  const ownerName = board.people.find((p) => p.key === owner)?.name ?? owner;
  const area = full?.area ?? '';
  const body = (full?.body ?? '').trim();
  const rows = useMemo<ActivityRow[]>(() => (full?.comments ?? []).map((c, i) => {
    const me = c.who === 'you';
    return { id: `c${i}`, at: c.at, who: me ? board.admin.name : c.who, kind: 'said', mine: me && board.you.admin, text: c.text };
  }), [full?.comments, board.admin.name, board.you.admin]);

  return (
    <div className="dv-cb-over" style={{ background: T.scrim }} onMouseDown={(e) => {
      if (e.target !== e.currentTarget) return;
      e.preventDefault();
      onClose();
    }}>
      <aside ref={panel} tabIndex={-1} role="dialog" aria-modal="true" aria-label={item?.title ?? t('planOpenItems')}
        className="dv-cb-peek" data-open-peek={id}>
        <header>
          {!!project && <><span className="in">{project.name}</span><i aria-hidden="true">/</i></>}
          <span className="in">{t('planOpenItems')}</span>
          <span className="tools"><Tool name={t('divanClose')} path={LINE.cross} onClick={onClose} /></span>
        </header>
        {!!item && (<>
          <div ref={scroll} className="body" tabIndex={-1}>
            <div className="main">
              <h1>{item.title}</h1>
              <section className="description">
                <h2>{t('boardDescription')}</h2>
                <div className="words">
                  {body ? <p className="said">{body}</p> : !!full && <p className="none" data-none="">{t('boardNoDescription')}</p>}
                </div>
              </section>
              <section className="activity" aria-label={t('boardActivity')}>
                <h2>{t('boardActivity')}</h2>
                {full ? <Activity rows={rows} sent={sent} /> : <div className="log" />}
              </section>
            </div>
            <div className="side">
              <div className="state" data-property={t('boardState')}>
                {mine ? (
                  <Chip name={t('boardState')} text={openStateName(state)} value={state}
                    onPick={(v) => { if (v !== state) void write(() => setOpenItem(hostKey, projectId, id, { state: v })).catch(() => {}); }}
                    choices={STATES.map((s) => ({ value: s, label: openStateName(s), lead: <Mark state={s} /> }))}>
                    <Mark state={state} /><span className="t">{openStateName(state)}</span><Line path={LINE.down} size={14} width={1.6} />
                  </Chip>
                ) : <Said lead={<Mark state={state} />} text={openStateName(state)} />}
              </div>
              <section className="details">
                <h2>{t('boardDetails')}</h2>
                <dl>
                  <Property label={t('planOwner')}><Said text={ownerName || t('none')} quiet={!ownerName} /></Property>
                  {!!area && <Property label={t('planArea')}><Said text={area} /></Property>}
                  <Property label={t('workProject')}>
                    <Said lead={!!project && <Monogram name={project.name} size={22} style={{ fontSize: 12 }} />} text={project?.name ?? ''} />
                  </Property>
                </dl>
              </section>
              {!!refused && <p role="alert" className="refused">{refused}</p>}
            </div>
          </div>
          {mine && (
            <CommentBox hostKey={hostKey} id={`open ${id}`} me={board.you.name} onSend={async (text) => {
              sent.current = true;
              try { await write(() => commentOpenItem(hostKey, projectId, id, text.slice(0, MAX_COMMENT), 'you')); } catch (e) { sent.current = false; throw e; }
            }} />
          )}
        </>)}
      </aside>
    </div>
  );
}
