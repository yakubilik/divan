/** What a product is still waiting on, and the thread under each one.
 *
 *  In the side column of a product's page, under the Timeline. The board and
 *  the timeline answer "what is happening" and "how did it get here", and
 *  between them they could not answer the question a person actually opens a product with:
 *  **what is this waiting for.** Quire read `closed beta` with nothing on the
 *  page saying the payment token had never been made or that the content was
 *  not wired up — both of them things no agent on this computer can do, so
 *  neither was ever a card.
 *
 *  So: not a card, and deliberately not on the board. A card is work an agent
 *  can be handed. These are the other kind — a token somebody has to make in a
 *  browser, a registrar sitting on a domain, a decision nobody has taken — and
 *  putting them in a column would promise a worker that is never coming.
 *
 *  Each is a post: a state, a line, what is actually needed under it, and a
 *  thread. Two voices write in the thread and it says which — a note from
 *  you is a decision ("Sam has the account"), a note from the assistant
 *  is a finding ("the key is still CHANGE_ME in prod"), and a finding read as a
 *  decision is how the wrong thing gets done.
 *
 *  The judgements are `openRows` in `lib/project.ts`; this is the arrangement.
 */
import { useState } from 'react';
import { uptime } from '../lib/format';
import { addOpenItem, commentOpenItem, setOpenItem } from '../lib/actions';
import { nothingOpen, openHost, openLine, openRows, type OpenRow } from '../lib/project';
import { unsent } from '../lib/drafts';
import { RADIUS, T } from '../lib/theme';
import { useDivanStore, type MergedProject } from '../lib/divan';
import type { DivanOpenState } from '../lib/protocol';
import { Button, Card } from '../ui/divan';
import { DictatingComposer } from './Mic';
import { t } from '../lib/i18n';

/** The states a person can move an item between from here, in the order a
 *  thing travels through them. `done` is the press on the card itself. */
/** The `dv-status` an item's state is drawn with: blocked is red, waiting on
 *  somebody is amber, to do is the empty ring. */
const STATE_KIND: Record<string, string> = { blocked: 'stuck', waiting: 'ask', todo: 'idle', done: 'done' };

const SMALL: React.CSSProperties = { height: 30, padding: '0 12px' };

const MOVES: { state: DivanOpenState; word: string }[] = [
  { state: 'blocked', get word() { return t('projectBlocked'); } },
  { state: 'waiting', get word() { return t('projectWaiting'); } },
  { state: 'todo', get word() { return t('projectToDo'); } },
];

export function StillOpen({ project: p, now }: { project: MergedProject; now: number }) {
  const rows = openRows(p, now, uptime);
  const [writing, setWriting] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);

  // A product is one row per machine, and a write names the machine that
  // holds it: an item is changed where it is kept, and a new one is added
  // where the items on this list are kept, so that it joins them.
  const at = (r: OpenRow | undefined) => (r ? (r.host ?? openHost(p, r.projectId)) : null) ?? p.hosts[0] ?? null;
  const host = at(rows[0]);
  const id = host ? p.ids[host] : null;
  const [adding, setAdding] = useState(false);

  /** Do it, then ask that machine for its board again, so everything else
   *  drawn from the product catches up with the change. Whether it went: what
   *  was typed for it is kept until it has. */
  const write = async (on: string, go: () => Promise<unknown>): Promise<boolean> => {
    setFailed(null);
    try {
      await go();
      void useDivanStore.getState().load(on);
      return true;
    } catch (e: any) {
      setFailed(e?.message ?? t('chatPaneThatDidNotReach'));
      return false;
    }
  };

  const open = rows.filter((r) => !r.done);
  const done = rows.filter((r) => r.done);

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 10, minWidth: 0 }}>
      <div className="dv-sec" style={{ margin: 0 }}>
        <h3>{t('stillOpeStillOpen')}</h3>
        {!!openLine(rows) && <span className="dv-meta">{openLine(rows)}</span>}
        {!!id && (
          <button type="button" className="dv-btn dv-btn--ghost dv-hit" style={{ height: 28, marginLeft: openLine(rows) ? 0 : 'auto' }}
            onClick={() => setWriting((w) => !w)}>{writing ? t('cancel') : t('stillOpeAdd')}</button>
        )}
      </div>

      {writing && id && host && (
        <Write
          busy={adding}
          onSave={async (fields) => {
            if (adding) return;
            setAdding(true);
            const went = await write(host, () => addOpenItem(host, id, fields));
            setAdding(false);
            if (went) setWriting(false);
          }}
        />
      )}

      {!rows.length && !writing && (
        <p style={{ margin: 0, fontSize: 13.5, lineHeight: '20px', color: 'var(--ink-2)' }}>
          {t('stillOpeNothingIsWaitingThat', { v1: nothingOpen() })}
        </p>
      )}

      <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
        {open.map((r) => (
          <Item key={r.key} row={r} onWrite={write} host={at(r)} />
        ))}
      </div>

      {/* What it was waiting for stays on the page once it is no longer waiting
          for it: a beta is partly described by the list it got through. */}
      {!!done.length && (
        <>
          <div className="dv-meta" style={{ paddingTop: 4 }}>{t('stillOpeSettled', { length: done.length })}</div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {done.map((r) => (
              <Item key={r.key} row={r} onWrite={write} host={at(r)} />
            ))}
          </div>
        </>
      )}

      {!!failed && (
        <div className="dv-meta" style={{ color: 'var(--red)' }}>{failed}</div>
      )}
    </div>
  );
}

function Item({ row: r, onWrite, host }: {
  row: OpenRow;
  onWrite: (host: string, go: () => Promise<unknown>) => Promise<boolean>;
  /** The computer that holds it. */
  host: string | null;
}) {
  const [open, setOpen] = useState(false);
  const [said, setSaid] = useState('');
  const [saying, setSaying] = useState(false);
  const projectId = r.projectId;
  const can = !!host && !!projectId;
  const toggle = () => setOpen((o) => !o);

  return (
    // The whole card is the press, not a word at the bottom of it. A post is
    // opened by pressing the post; a small `say something` under each one was a
    // second thing to aim at and read as a button that did something else.
    //
    // A div with a role rather than the card's own `onClick`, which draws a
    // <button>: this one has buttons inside it, and a button inside a button
    // is not a thing a browser will let either of them be.
    <div
      role="button" tabIndex={0} aria-expanded={open}
      title={open ? t('stillOpeCloseTheThread') : t('stillOpeOpenTheThread')}
      onClick={toggle}
      onKeyDown={(e) => {
        if (e.target !== e.currentTarget) return;
        if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); toggle(); }
      }}
      className="dv-glass" data-state={r.state}
      style={{
        cursor: 'pointer', borderRadius: 'var(--radius-md)', padding: '12px 14px',
        display: 'flex', flexDirection: 'column', gap: 10,
        // Grey rather than faint: a fade is the one thing the palette cannot
        // make legible.
        color: r.done ? 'var(--ink-2)' : undefined,
      }}
    >
      <div style={{ display: 'flex', alignItems: 'baseline', gap: 10, minWidth: 0 }}>
        <span className={`dv-status dv-status--${STATE_KIND[r.state] ?? 'idle'}`} style={{ flex: 'none' }}><i />{r.label}</span>
        <div style={{
          flex: 1, minWidth: 0, fontSize: 14, fontWeight: 600,
          textDecoration: r.done ? 'line-through' : undefined,
        }}>{r.title}</div>
        {!!r.area && <span className="dv-meta" style={{ flex: 'none' }}>{r.area}</span>}
      </div>

      {!!r.body && (
        <div style={{ fontSize: 13, lineHeight: '19px', color: 'var(--ink-2)' }}>{r.body}</div>
      )}

      <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
        <span className="dv-meta">{r.since}</span>
        {/* How much has been said, as a fact and not as a control: the thread
            is shut until the card is pressed, and this is what says there is
            one to open. */}
        {!!r.thread && (
          <span className="dv-meta" style={{ color: 'var(--ink-2)' }}>{r.thread}</span>
        )}
        {/* The buttons are their own presses. Without this a press on `Done`
            would settle the item and flap the thread open in the same click. */}
        {can && (
          <span
            onClick={(e) => e.stopPropagation()}
            style={{ marginLeft: 'auto', display: 'flex', gap: 6, cursor: 'default' }}
          >
            {!r.done && MOVES.filter((m) => m.state !== r.state).map((m) => (
              <button key={m.state} type="button" className="dv-btn dv-btn--ghost dv-hit" style={SMALL}
                onClick={() => void onWrite(host!, () => setOpenItem(host!, projectId, r.id, { state: m.state }))}>{m.word}</button>
            ))}
            {!r.done && (
              <button type="button" className="dv-btn dv-hit" style={SMALL}
                onClick={() => void onWrite(host!, () => setOpenItem(host!, projectId, r.id, { state: 'done' }))}>{t('loginDone')}</button>
            )}
            {r.done && (
              <button type="button" className="dv-btn dv-hit" style={SMALL}
                onClick={() => void onWrite(host!, () => setOpenItem(host!, projectId, r.id, { state: 'todo' }))}>{t('stillOpeReopen')}</button>
            )}
          </span>
        )}
      </div>

      {open && (
        // Reading and typing in the thread are not presses on the card.
        <div
          onClick={(e) => e.stopPropagation()}
          style={{
            display: 'flex', flexDirection: 'column', gap: 8, cursor: 'default',
            borderTop: '1px solid var(--hairline)', paddingTop: 10,
          }}
        >
          {!r.comments.length && (
            <div style={{ fontSize: 12.5, color: 'var(--ink-3)' }}>{t('stillOpeNothingSaidAboutThis')}</div>
          )}
          {r.comments.map((m, i) => (
            <div key={i} style={{ display: 'flex', gap: 8, alignItems: 'baseline' }}>
              <span className="dv-meta" style={{ flex: 'none', fontWeight: 600, color: m.who === 'hermes' ? 'var(--ink-3)' : 'var(--ink-2)' }}>{m.who}</span>
              <span style={{ flex: 1, minWidth: 0, fontSize: 13, lineHeight: 1.5 }}>{m.text}</span>
            </div>
          ))}
          {can && (
            <DictatingComposer
              hostKey={host}
              placeholder={t('stillOpeSaySomethingAboutThis')}
              value={said} onChange={setSaid}
              style={{ margin: 0 }}
              onSend={async () => {
                const text = said.trim();
                if (!text || saying) return;
                const typed = said;
                setSaying(true);
                // Out of the box once it is in the thread; what was typed
                // meanwhile stays.
                if (await onWrite(host!, () => commentOpenItem(host!, projectId, r.id, text, 'you'))) {
                  setSaid((was) => unsent(was, typed));
                }
                setSaying(false);
              }}
            />
          )}
        </div>
      )}
    </div>
  );
}

/** Writing one down: the line, what is needed, and which of the three it is.
 *  Nothing else — an item somebody has to fill a form in for is an item nobody
 *  writes down at the moment they notice it. */
function Write({ onSave, busy }: {
  onSave: (fields: { title: string; body: string; state: DivanOpenState; owner: string }) => void;
  /** Being added: the form stays, as typed, until it has been. */
  busy: boolean;
}) {
  const [title, setTitle] = useState('');
  const [body, setBody] = useState('');
  const [owner, setOwner] = useState('');
  const [state, setState] = useState<DivanOpenState>('todo');

  return (
    <Card raised radius={RADIUS.tile} style={{ gap: 10, padding: '12px 14px' }}>
      <input
        autoFocus type="text" value={title} placeholder={t('stillOpeWhatIsItIn')}
        onChange={(e) => setTitle(e.target.value)}
        style={{
          width: '100%', boxSizing: 'border-box', background: T.s2, color: T.ink,
          border: 'none', outline: 'none', borderRadius: 10, padding: '8px 10px',
          font: 'inherit', fontSize: 15, fontWeight: 600,
        }}
      />
      <textarea
        value={body} rows={3} placeholder={t('stillOpeWhatActuallyHasTo')}
        onChange={(e) => setBody(e.target.value)}
        style={{
          width: '100%', boxSizing: 'border-box', background: T.s2, color: T.ink,
          border: 'none', outline: 'none', borderRadius: 10, padding: '8px 10px',
          font: 'inherit', fontSize: 13.5, lineHeight: 1.5, resize: 'none',
        }}
      />
      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
        {MOVES.map((m) => (
          <Button
            key={m.state} small face={state === m.state ? 'ink' : 'outline'} label={m.word}
            onClick={() => setState(m.state)}
          />
        ))}
        <input
          type="text" value={owner} placeholder={t('stillOpeOnWhomOptional')}
          onChange={(e) => setOwner(e.target.value)}
          style={{
            flex: 1, minWidth: 0, background: 'transparent', color: T.ink, border: 'none',
            outline: 'none', font: 'inherit', fontSize: 13, textAlign: 'right',
          }}
        />
        <Button
          small face="ink" label={t('preferenAdd')} disabled={!title.trim() || busy}
          onClick={() => onSave({ title: title.trim(), body: body.trim(), state, owner: owner.trim() })}
        />
      </div>
    </Card>
  );
}
