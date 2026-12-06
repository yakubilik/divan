# Brand packs: white labeling Divan

A brand pack gives Divan another name, palette, typeface, icons and logo on
one computer, without a fork and without a build. It is a folder of local
files the daemon reads and hands to the phone app and the web panel over the
socket (`brand.get`, see [PROTOCOL.md](PROTOCOL.md)). It works the way a
language pack does (`daemon/divan/lang.py`): the clients keep what they were
given, so the next launch is drawn in the brand before any socket is open, and
a computer without a pack never takes a brand away.

With no pack anywhere, nothing changes: Divan looks exactly as it always has.

A complete example is [examples/brand/](examples/brand/), a made-up brand
called Harbor.

## Where the pack lives

The daemon looks in one folder, the first of these that applies:

1. `$DIVAN_BRAND_DIR`, when it is set;
2. `<divan home>/brand` (the home is `$DIVAN_HOME`, else `~/.divan`);
3. the machine's shared pack, `/Users/Shared/divan/brand`
   (`$DIVAN_SHARED_BRAND_DIR` moves it), so every person's daemon on a shared
   Mac wears the same brand. It is read only when nobody but its owner (that
   user, root or an administrator) can change it: no group or world write bit
   and no ACL that grants a change, on the folder, its parent or anything in
   it. A home that has its own `brand` folder never reads the shared one.

To try the example:

```bash
cp -R docs/examples/brand ~/.divan/brand
```

Then reconnect the phone or reload the panel. The daemon notices a changed
pack without a restart (it compares every file's size and time).

## The folder

```
brand/
  brand.json            the manifest, below
  fonts/                .ttf, .otf or .woff2
  icons/                .svg, one per icon
  logo/                 .svg or .png
```

Only `brand.json` is required, and every field in it is optional. Paths in it
are relative to the folder, use `/`, and must stay inside it: an absolute
path, a `..`, or a symlink anywhere on the way (the folder itself included) is
refused.

## brand.json

```json
{
  "name": "Harbor",
  "short_name": "Harbor",
  "tagline": "Your agents, in port.",
  "tokens": {
    "light": { "amber": "#1f6feb", "bg": "#eef3f8" },
    "dark":  { "amber": "#58a6ff", "bg": "#0d1520" }
  },
  "fonts": {
    "ui":   { "400": "fonts/Brand-Regular.ttf", "600": "fonts/Brand-SemiBold.ttf" },
    "mono": { "400": "fonts/BrandMono-Regular.ttf" }
  },
  "icons": { "search": "icons/search.svg", "check": "icons/check.svg" },
  "logo": { "mark": "logo/mark.svg", "favicon": "logo/favicon.svg" }
}
```

| Field | What it is | Limits |
|---|---|---|
| `name` | What the app calls itself: the page title, the welcome screen's label | up to 64 printable characters |
| `short_name` | The word beside the mark in the panel's top bar (falls back to `name`) | up to 24 |
| `tagline` | A line about the brand; carried to the clients, not drawn yet | up to 140 |
| `tokens` | `{light?, dark?}`, each `{token: colour}`: colours laid over Divan's own | known tokens, valid colours |
| `fonts` | `{ui?, mono?}`, each `{weight: file}` with weights `100` to `900` | `.ttf` `.otf` `.woff2`, 512 KB each |
| `icons` | `{name: file}`: an SVG drawn in place of Divan's icon of that name | `.svg`, 32 KB each |
| `logo` | `{mark?, favicon?}`: the seal's replacement, and the browser tab's icon | `.svg` `.png`, 256 KB each |
| `about` | A note for whoever reads the file; ignored | |

The whole pack's files are sent inline, as data URIs, and together may not
pass 2 MB; a file named twice (one font for several weights) is sent once.

### What is checked, and what happens to a mistake

Nothing in a pack can stop the daemon. Every value is checked on its own, and
one that is not understood is left out with a line in the daemon's log (once
per pack) while the rest is served: an unknown field or token, a colour that
is not one, a weight that is not a hundred, a file that is missing, too large,
of the wrong kind or outside the folder, an SVG that holds a script, an event
handler, an entity or a link to anything but itself. A `brand.json` that is
not a JSON object is no brand at all. The phone and the panel check the colours
and the token names again, whatever a computer sends.

### Colour tokens

A colour is `#rgb`, `#rgba`, `#rrggbb`, `#rrggbbaa`, `rgb(...)` or
`rgba(...)`, nothing else, so it means the same on a phone and in a browser.
The tokens are Divan's own names (`app/src/tokens.ts`, `web/src/lib/theme.ts`;
`design/divan/TOKENS.md` describes each):

| Token | Role | Design sheet property |
|---|---|---|
| `bg` | the page | `--canvas` |
| `s1` | first surface: a card, a row | `--glass-1` |
| `s2` | second surface: selected, raised | `--glass-2` |
| `sLift` | what stands out: the composer | `--glass-strong` |
| `line` | the 1px edge of every surface | `--glass-edge` |
| `line2` | separators, the neutral chip fill | `--hairline` |
| `ink` | primary text, the primary button | `--ink` |
| `onInk` | text on an ink fill | `--on-ink` |
| `ink2` | secondary text | `--ink-2` |
| `ink3` | meta, timestamps, placeholders | `--ink-3` |
| `amber` | the accent: needs you | `--amber` |
| `amberBg` | behind the accent | `--amber-wash` |
| `onAmber` | text on the accent | `--on-amber` |
| `amberRing` | the edge of a card that is asking | |
| `red` | stuck, failed | `--red` |
| `redBg` | behind a red word | |
| `run` | running, healthy | `--run` |
| `runBg` | behind a green word | |
| `sh` | what a shadow is made of | |
| `scrim`, `execLine`, `execInk` | the panel only: the dim behind a sheet, the unassigned ticket's square | |

On the phone the colours are merged over Divan's palette per scheme
(`app/src/brand.ts`, read through `app/src/theme.ts`). On the panel they become
CSS custom property overrides of both the panel's `--dv-*` properties and the
design sheet's own (the right-hand column), on top of
`web/src/styles/divan-tokens.css` (`web/src/lib/brand.ts`).

Mind the contrast: a pack that sets `bg` should set the inks too. Divan's own
values are chosen to read at 4.5:1 or better; a pack's are not checked.

### Fonts

`ui` is the typeface of everything; `mono` of numbers, code and meta. A role
the pack leaves out stays Geist or Geist Mono, and so does a weight the phone
could not load. On the phone each weight is loaded with expo-font from a file
written to the cache, and a text is drawn in the loaded weight nearest to the
one it asks for; the phone loads `.ttf` and `.otf` only, so a pack meant for
both should not rely on `.woff2`. On the panel the files are declared with
`@font-face` under the names `Geist` and `Geist Mono`, so every place that
names the typeface draws the pack's.

Only ship fonts you may redistribute. The example uses Poppins, under the SIL
Open Font License (`examples/brand/fonts/OFL-Poppins.txt`).

### Icons

An icon file is an SVG drawn in one colour: use `currentColor` (or any single
colour) for the shape. The phone draws it with `currentColor` set to the colour
the icon was asked for; the panel uses it as a mask filled with that colour, so
the colours in the file do not matter there.

Names are lower case letters, digits and `_`. The phone matches the Material
Symbols names it draws (`app/src/icons.gen.ts`: `search`, `check`, `settings`,
`chevron_left`...); the panel matches the names of its kit icons
(`P` in `web/src/ui/kit.tsx`: `search`, `check`, `plus`, `folder`...). A name
both of them use, like `search` or `check`, is replaced on both. An icon the
pack does not name is Divan's own.

### Name and logo

`logo.mark` stands in for the Divan seal: on the phone's welcome screen, and in
the panel's top bar beside `short_name`. `logo.favicon` is the browser tab's
icon (the mark when it is missing), and `name` is the page title and the
welcome screen's label.

## How a client keeps a brand

`brand.get` is asked on every connect, with the version the client already
holds (`have`). The answer is kept on the phone (`brand-pack.json` in the app's
documents) and in the browser (`localStorage`, `rac.brand`), and read back at
the next launch before any socket opens. An empty answer (a computer without a
pack, or the version already held) changes nothing: a phone that talks to two
computers, one branded and one not, stays branded. A different brand replaces
the one held. To go back to Divan's own look on a client, sign it out of the
computers and reinstall, or install a pack that sets only `name: "Divan"`.

## Not supported yet

These need a new build of the app, and are left for a later change:

- the iOS home-screen icon, the splash screen, the bundle identifier and the
  App Store name;
- the web panel's home-screen icon (`apple-touch-icon`);
- the design gallery's own frames, which stay Divan's so they can be held up
  against the artboards;
- text that names Divan inside a sentence (such as the composer's "Tell Divan
  what to do."), which is copy rather than a name field.
