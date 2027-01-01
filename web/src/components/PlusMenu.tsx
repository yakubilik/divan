/** The + at the left of a chat's box, and the two round buttons it opens into.
 *
 *  It used to open the file picker and nothing else. Now a press splits two
 *  droplets off it — Attach file, and Photo, which asks the browser for images
 *  only — and a second press, Esc, a press anywhere else or a pick merges them
 *  back in. What a pick hands over is not this file's business: both buttons
 *  only open one of the box's own hidden inputs, so the files go the way they
 *  always went (`ChatComposer`'s `addFiles`), held or uploaded as before.
 *
 *  The liquid is liquid-gooey's (https://libraries.dev/gooey): one SVG blob
 *  under each button, run through a goo filter so that touching blobs merge.
 *  The motion and the look are the ones the owner approved in the
 *  divan-board-design gooey demo (`?demo=composer`): a bouncy split, a quick
 *  merge back, a flat surface with only the 1px edge every surface wears. The
 *  buttons are transparent; the blob is their surface, so its colour is a
 *  theme token passed as a CSS variable and follows both themes by itself.
 *
 *  Nothing around it moves. The + keeps the slot it always had in the row, and
 *  the droplets travel in a layer laid over it that takes no room and no
 *  presses of its own — only the buttons in it do.
 */
import { useEffect, useRef, useState } from 'react';
import { Liquid } from 'liquid-gooey';
import { t } from '../lib/i18n';
import { C, outline } from '../lib/theme';
import { Icon, P } from '../ui/kit';

/** Where each droplet lands, in discs from the +: an arc up and to the right,
 *  the demo's with one droplet fewer. Right rather than left because the + is
 *  at the box's left edge — in the 350 pt chat window there are a few points of
 *  room to that side, and a whole message list above. */
const FAN = [
  { key: 'file', x: 0, y: -1.75 },
  { key: 'photo', x: 1.25, y: -1.65 },
  { key: 'secret', x: 2.45, y: -1.35 },
] as const;

/** The layer the droplets travel in, in discs: wide and tall enough for the
 *  farthest one, which is what the goo filter is cut to. */
const REACH = { w: 3.6, h: 2.85 };

/** The demo's timing: out with an overshoot, so the droplets bounce off the
 *  +, and back without one, quicker. */
const OPEN = { duration: 560, ease: 'cubic-bezier(0.34, 1.56, 0.64, 1)' };
const CLOSE = { duration: 300, ease: 'cubic-bezier(0.22, 1, 0.36, 1)' };

/** liquid-gooey measures with a ResizeObserver and asks matchMedia about
 *  motion without checking either is there, and a throw in here would take
 *  the whole chat box down with it. Every browser the panel runs in has both;
 *  a document that has not (the tests' jsdom) gets the same buttons, moved
 *  without the liquid. */
export const pours = () => typeof window !== 'undefined' && typeof window.matchMedia === 'function'
  && typeof ResizeObserver === 'function';

type GroupProps = React.ComponentProps<typeof Liquid>;
type ItemProps = React.ComponentProps<typeof Liquid.Item>;

function StillGroup({ className, style, children }: GroupProps) {
  return <div className={className} style={{ position: 'relative', ...style }}>{children}</div>;
}

function StillItem({ x = 0, y = 0, className, style, children }: ItemProps) {
  return (
    <div className={className} style={{ display: 'inline-block', ...style, transform: `translate(${x}px, ${y}px)` }}>
      {children}
    </div>
  );
}

export function PlusMenu({ press, glyph, onAttach, onPhoto, onSecret }: {
  /** A disc's size as CSS: the same one the box's other discs are. */
  press: string;
  /** The + glyph's size; the droplets' are a little smaller. */
  glyph: number;
  /** Opens the box's file picker. */
  onAttach: () => void;
  /** Opens the box's picker for pictures. */
  onPhoto: () => void;
  /** Opens the masked secret dialog. */
  onSecret?: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [pour] = useState(pours);
  const Group = pour ? Liquid : StillGroup;
  const Item = pour ? Liquid.Item : StillItem;
  // The droplets travel in pixels and a disc is a CSS length (44 on the phone
  // layout), so the + is measured as the menu opens.
  const [unit, setUnit] = useState(36);
  const slot = useRef<HTMLDivElement>(null);
  const plus = useRef<HTMLButtonElement>(null);

  const toggle = () => {
    if (!open) setUnit(slot.current?.offsetWidth || unit);
    setOpen(!open);
  };
  /** A pick closes the menu and opens the picker in the same press: the
   *  browser only shows a file dialog for a press it has just seen. Focus goes
   *  back to the +, since the button that had it is about to be put away. */
  const pick = (go: () => void) => {
    setOpen(false);
    plus.current?.focus();
    go();
  };

  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => {
      if (slot.current && !slot.current.contains(e.target as Node)) setOpen(false);
    };
    // Caught before anything else hears it: the Esc that puts the menu away
    // is not also the one that discards a dictation or shrinks a pane.
    const esc = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      e.preventDefault();
      e.stopPropagation();
      setOpen(false);
      plus.current?.focus();
    };
    window.addEventListener('mousedown', away);
    window.addEventListener('keydown', esc, true);
    return () => {
      window.removeEventListener('mousedown', away);
      window.removeEventListener('keydown', esc, true);
    };
  }, [open]);

  const disc: React.CSSProperties = {
    width: press, height: press, borderRadius: '50%', padding: 0, margin: 0,
    display: 'flex', alignItems: 'center', justifyContent: 'center',
    background: 'transparent', border: 'none', cursor: 'pointer',
  };
  const items = [
    { ...FAN[0], label: t('chatCompAttachFile'), icon: P.clip, go: onAttach },
    { ...FAN[1], label: t('chatCompPhoto'), icon: P.image, go: onPhoto },
    ...(onSecret ? [{ ...FAN[2], label: t('chatCompSecret'), icon: P.key, go: onSecret }] : []),
  ];
  const here = { position: 'absolute', left: 0, bottom: 0 } as const;
  return (
    <div
      ref={slot} data-plus-menu={open ? 'open' : 'closed'}
      // Tabbing on past the last droplet is leaving the menu, like a press
      // elsewhere is.
      onBlur={(e) => {
        const next = e.relatedTarget as Node | null;
        if (next && !e.currentTarget.contains(next)) setOpen(false);
      }}
      style={{ position: 'relative', flexShrink: 0, width: press, height: press, zIndex: 2 }}
    >
      <Group
        className="dv-plus-menu" fill={C.surface2} shadow={outline(C.border)} blur={7} contrast={20}
        style={{
          ...here, width: `calc(${press} * ${REACH.w})`, height: `calc(${press} * ${REACH.h})`,
          pointerEvents: 'none',
        }}
      >
        <Item style={{ ...here, zIndex: 1 }}>
          <button
            ref={plus} type="button" data-plus-menu-toggle="" onClick={toggle} aria-expanded={open}
            aria-label={open ? t('chatCompCloseMenu') : t('chatCompAddFileOrPhoto')}
            title={open ? t('chatCompCloseMenu') : t('chatCompAddFileOrPhoto')}
            style={{ ...disc, pointerEvents: 'auto' }}
          >
            <span className="dv-plus-menu-plus"><Icon path={P.plus} size={glyph} color={C.text} /></span>
          </button>
        </Item>
        {items.map((item, i) => (
          <Item
            key={item.key} style={here}
            x={open ? item.x * unit : 0} y={open ? item.y * unit : 0}
            transition={open ? OPEN : CLOSE}
            delay={open ? i * 45 : (items.length - 1 - i) * 25}
          >
            {/* Put away under the + while closed: not pressable, not in the
                tab order, not read out. */}
            <button
              type="button" data-plus-menu-item={item.key} onClick={() => pick(item.go)}
              disabled={!open} aria-hidden={open ? undefined : true}
              aria-label={item.label} title={item.label}
              style={{ ...disc, pointerEvents: open ? 'auto' : 'none' }}
            >
              <span className="dv-plus-menu-icon" style={{ transitionDelay: open ? `${130 + i * 45}ms` : '0ms' }}>
                <Icon path={item.icon} size={glyph - 2} color={C.text} width={2} />
              </span>
            </button>
          </Item>
        ))}
      </Group>
    </div>
  );
}
