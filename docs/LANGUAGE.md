# Languages

The repository is English, and so is everything Divan shows until a person
picks another language. The words of another language are kept out of the
repository, in language packs on the computer; the clients and the daemon read
them key by key and fall back to English for any key a pack lacks.

## The setting

Both clients have a Language setting: **System**, **English** or the other
language (today Turkish).

| | Where it is | Where it is kept | What System follows |
|---|---|---|---|
| App | Settings › This phone › Language | the phone's preferences (`Prefs.lang`, SecureStore) | the computer's `default_lang`, else the phone's language (`expo-localization`) |
| Web panel | Preferences › Appearance › Language | this browser (`localStorage["rac.lang"]`) | the computer's `default_lang`, else the browser's language (`navigator.language`) |

A computer can name the language System opens in: `default_lang = "tr"` (or
`"en"`) at the top of its `config.toml`, sent in `host_info`. Then System is
that language on every phone and browser connected to it, whatever the device's
language; a person who picks English or Turkish still gets their pick. The
panel takes it from the computer it is served from and keeps it in this browser
(`rac.langDefault`) so the next load opens in it.

Without `default_lang`, System is Turkish only when the device's language is;
any other language is English. Dates, times and numbers follow the chosen language too (`locale()`
in `app/src/i18n.ts` and `web/src/lib/i18n.ts`).

With English chosen, or with no pack on the computer, both clients show exactly
the English of their string tables.

## The language the agents speak

`language = "tr"` (or any other code) at the top of `config.toml` is the
language this computer's agents speak, which is not the screens' language
(`default_lang`). Every session's preamble then says that every line to the
person, a turn a background result woke included, every ticket or card an agent
opens or edits and every message it sends to another chat or another Divan is
in that language; code, commits and repository files keep the repository's own
rule. Claude chats are reminded of it again before each turn's first word and
after each tool call (`ClaudeProvider._language_line`). The queue takes it as
its `owner_language` when its own `config.json` names none: it tells the worker and
the verifier to write their summaries for the owner in it (never what goes to git), and
words its own notifications, pushes and board notes from `<lang>/ustabasi/*.json`, English
where a pack lacks a line. The queue's lines on a Plane item are worded from
`<lang>/daemon/plane.json`. Without it,
an agent follows the language of the person's own messages. A running daemon
takes a change at its next start; a chat already open keeps the line it started
with until its session is started again.

## What reads a pack

| Words | English (in the repository) | Pack |
|---|---|---|
| The app's screens | `app/src/i18n.ts` | `<lang>/app/i18n.json`, then `<lang>/app/i18n-talk.json` |
| The panel's screens | `web/src/lib/i18n.ts` | `<lang>/web/i18n.json` |
| Daemon error codes | `ERR_KEYS` / `ERR_GENERAL` in both tables | the same two packs (`err…` keys) |
| Push notifications | `PUSH_TEXT`, `LINK_PUSH_TEXT`, `TUNNEL_PUSH_TEXT`, `CAPTCHA_PUSH_TEXT`, `HANDOVER_PUSH_TEXT` in `daemon/divan/server.py` | `<lang>/daemon/server.json`: `push_text`, `link_push`, `tunnel_push`, `captcha_push`, `handover_push` |
| The queue's pushes | `PUSH_LINE` (`words.PUSH`) in `ustabasi/ustabasi/words.py` | `<lang>/ustabasi/push.json` in the queue's `owner_language`; then, for a phone in another language, `<lang>/daemon/server.json`: `ustabasi_push` |
| The queue's notifications and the questions it asks | `NOTIFY` in `ustabasi/ustabasi/words.py` | `<lang>/ustabasi/notify.json` |
| The queue's notes on a ticket and a board card (a step's note, the line under a ticket) | `EVENTS` in `ustabasi/ustabasi/words.py` | `<lang>/ustabasi/events.json` |
| The queue's comments on a Plane item | `SAID` in `daemon/divan/plane_sync.py` | `<lang>/daemon/plane.json`, in the daemon's `language` |
| House style local examples and turn reminder | `daemon/divan/house_style.md` (`preamble.style_block`, `preamble.style_reminder`) | `<lang>/daemon/style.json` (`prompt`, `reminder`) |

A queue push is the ticket's title and the words for what happened (`PUSH_LINE`);
a title too long for the banner is shortened, never those words, so a phone
in another language always gets them in its own (`ustabasi/bin/divan_push.py`).

The app and the panel `{"strings": {key: text}}` packs reach the clients
through `lang.get` (docs/PROTOCOL.md). A pushed notification is worded on the
computer, in the language of the phone it goes to: the app sends its language
in `hello` and again with `device.prefs` when the setting changes.

A text in a pack may leave out a `{placeholder}` of the English (Turkish has no
use for the English plural `{s}`), but it must not bring one the English does
not have: `t()` only fills in the names the English uses.

## Where the packs are

A pack is found the way `daemon/divan/lang.py` finds it, first match wins:

1. `$DIVAN_LANG_DIR`
2. `<DIVAN_HOME>/lang` (normally `~/.divan/lang`)
3. `/Users/Shared/divan/lang`, the computer's shared copy, read only when
   nobody but its owner (this user, root or an administrator) can change it:
   no write bit for group or others and no ACL granting one

The working copy of the Turkish pack is the maintainer's `~/.divan/lang/tr`;
that is where it is written and corrected. It is installed for every account on
the computer by copying the changed files into the shared directory, with
nobody but the owner able to write them:

```sh
cd ~/.divan/lang/tr
for f in app/i18n.json web/i18n.json daemon/server.json daemon/style.json ustabasi/notify.json ustabasi/push.json ustabasi/events.json; do
  install -m 0644 "$f" "/Users/Shared/divan/lang/tr/$f"
done
```

A pack is plain JSON and needs no restart of the clients: the panel and the app
ask for it again when they connect.

## Keeping a pack complete

A key added to either table is English until the pack has it. To see what a
pack lacks:

```sh
node scripts/lang-missing.cjs tr              # each table, and every missing key
node scripts/lang-missing.cjs tr --template   # the missing keys with their English, as JSON
node scripts/lang-missing.cjs tr --json       # the whole report, as JSON
DIVAN_LANG_DIR=/Users/Shared/divan/lang node scripts/lang-missing.cjs tr
```

It exits 0 when nothing is missing and no placeholder is unknown, and 1
otherwise. The suites check the same thing when the machine running them has
the pack (`app/scripts/test-language.cjs`, `web/scripts/test-language.mjs`);
without one, as on GitHub, they skip that part.

A key in the table only helps if the screens read it. `web/scripts/test-language-ui.mjs`
(`npm run test:ui` in `web/`) opens every page of the panel in a browser with a
made-up pack that wraps each key's English in `«…»`, and fails on any visible
text the panel wrote without the markers: English written straight into a
screen. With English chosen, or no pack, it checks that no marker shows at all.

## Writing Turkish

The Turkish is casual developer Turkish, as a colleague would say it. The words
developers say in English stay English: commit, branch, build, deploy, push,
pull, merge, ticket, worker, daemon, token. The board's columns keep their
English names (Ice Box, Queued, In Progress, Review, Done), since an agent and a
ticket refer to them by those names.
