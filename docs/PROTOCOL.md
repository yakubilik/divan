# WebSocket protocol (v1)

Endpoint: `ws://<host>:8790/ws?token=<token>` (or `Authorization: Bearer`).
A wrong token closes with 4401. So does a token used at the wrong door: a
device made by `web --at` is answered only through the tunnel, and every other
device only off it. Through the tunnel, five failed attempts from one
`CF-Connecting-IP` address within ten minutes lock that address out for ten
more (`docs/TUNNEL.md`); off it, failures are counted and nothing more.

## Envelope

Request (client → daemon):
```json
{"id": 12, "type": "chat.send", "data": {...}}
```
Reply:
```json
{"id": 12, "type": "ok", "data": {...}}
{"id": 12, "type": "error", "data": {"message": "..."}}
```
Event (daemon → client, unasked):
```json
{"type": "event", "event": "text.delta", "chat_id": "ab12", "seq": 1042, "data": {...}, "ts": 1757000000.1}
```
`seq` is set on durable events (the ones written to SQLite) and `null` on live
ones. After a reconnect, `chat.get {since_seq}` replays the durable events that
were missed. Ask from the last `seq` held when the old socket went, not from the
newest one in hand: the new socket delivers live events as soon as it is up,
before the client has asked, and asking forward from those skips the gap.

Every connected client has a queue of its own on the daemon side, and a writer
that drains it. A client that stops accepting — a phone in a pocket, a laptop
that slept — is closed once it falls a thousand events behind or takes twenty
seconds over one message, rather than waited for: a turn awaits the events it
emits, so waiting on one dead socket used to stop the turn itself, and every
other device watching it. The answer to a `ping` is the one exception to the
queue's order: it carries no state, so it goes out ahead of whatever is queued,
and a heartbeat is never stuck behind a history replay or a long stream.

A socket opened with `&parts=1` beside the token takes a long message in parts.
Any message longer than 32768 characters comes as consecutive frames
```json
{"type": "part", "msg": 7, "part": 0, "of": 41, "data": "{\"id\": 2, \"type\": \"ok\", ..."}
```
whose `data`, joined in order from `part` 0 to `of - 1`, is the message's own
text: parse it and read it as if it had come whole. Nothing but a `ping`'s
answer comes between two parts of a message. The daemon writes a frame whole
and its next send waits for that frame to drain, so a 1.3 MB `chat.list` reply
in one frame used to hold the heartbeat's answer for as long as the phone took
to read all of it — past the phone's patience and past the twenty seconds
above (#726). A client without `parts=1` gets every message whole.

A socket opened with `&once=1` beside the token is a one-shot: a client asking
one thing of a computer it is not connected to (the phone reads every paired
computer for its Divan screens). The daemon logs it at debug as a one-shot
socket, not as the device connecting and disconnecting.

## Requests

| type | data | returns |
|---|---|---|
| `hello` | `{device_name?, push_token?, reconnect?, lang?}` | `{host, catalog, device}` — `lang` (`en`, `tr`) is the language the client is shown in, which the computer words this device's notifications in (`push_text`, `link_push`, `captcha_push` and `tunnel_push` of its pack `<lang>/daemon/server.json`, English for anything the pack lacks); any other value is ignored. `reconnect: {reason, code, offline_s, silent_s?}` is why the last socket went, for the daemon's log: `offline_s` from when the client noticed, `silent_s` from the last thing the old socket delivered (they differ by however long the phone slept) |
| `ping` | – | `{ts}` — the client's heartbeat. A socket can die without either end being told (the computer slept, a NAT dropped an idle flow) and the client goes on reporting it open while the turn it is watching silently stops arriving. Both clients ask every 15 s and give up on the socket after 10 s of silence (the phone after two such misses). The phone also pings with a 2 s limit before sending a request on a socket that has said nothing for longer than a heartbeat, and on a foreground return; a socket that has been silent that long on a foreground return is replaced without asking |
| `host.info` | – | host information |
| `client.note` | `{kind, data?}` | `{logged}` — something a client saw that only it could see, written into the daemon's log and nowhere else: `kind` is a short name (`send.lost`: a tap on the send button that no press followed, with where the finger was and how far the press got), `data` a small JSON of numbers and flags, never message text. Capped at 600 characters and twenty a minute per device (`logged: false` past that). Not an event, and nothing acts on it; a daemon from before this answers `unknown type`, which the client ignores |
| `host.models` | – | `{claude: {models, older_models, efforts, perm_modes, default_perm_mode, ranked, top}, codex: {...}, gemini: {...}}` — `older_models`, `ranked` and `top` are what a picker shows first and under More (below); `default_perm_mode` is what a chat opens in when `chat.create` names none, and what both clients offer first; it is `bypass` for every tool |
| `host.projects` | – | `{projects: [{path,name,is_git}], roots}` |
| `host.default_cwd` | `{cwd?}` | `{cwd, chosen}` — the folder a new chat opens in when nothing more specific was chosen (no product page, no folder picked): the one answer both clients use, and what `chat.create` without a `cwd` opens in. With `cwd`, sets it (written to config.toml as `default_cwd`, told to every client as `host.status`); an empty or null `cwd` goes back to the first root. A folder outside the roots or not there is refused. `chosen` is whether one was set; `host.info` carries the same pair as `default_cwd` and `default_cwd_chosen`. A chosen folder that later disappears falls back to the first root |
| `host.git` | `{paths?}` | `{repos: {<path>: {is_git, branch, dirty, staged, untracked, subject, author, committed_at}}}` — read-only git status, for the desktop panel's project grid. Without `paths`, every allowed project. Runs in a thread pool behind a 20 s cache. `host.projects` does not carry this: the phone's folder picker would have to wait on dozens of git calls every time it opened. |
| `device.prefs` | `{push_approval?, push_done?, push_token?, lang?}` | the device's current preferences. `lang` is the same as in `hello`, sent when the language is changed in the client's settings |
| `device.revoke_self` | – | `{}` after revoking this device's token; clients wait for this acknowledgement before closing the socket and forgetting the pairing. An unconfirmed request is not proof of revocation; offline forgetting is local only |
| `pair.phone` | – | `{link, expires_at, expires_in, svg, phone_paired}` — a link pairing code for a phone, as `divan pair --link` prints it (`divan://link?…`, see *The link door*), and that link as a QR code in SVG, dark on a white ground, for the panel to show as an image. Good once, for `expires_in` seconds (ten minutes) from when it was made, and while the device that asked for it is still paired; `expires_at` is the same moment on this computer's clock, and a client asks again shortly before it, since its own clock may not agree. Every answer is a new code; an expired one is swept when the next is made, and a revoked device's unused codes are dropped with it. `phone_paired` is whether a phone is paired here already (a device the app said `hello` from, or one with a push token). A tunnel whose carrier did not open is left out of the link and does not count as a way. `link_off` when the link door is not open, which does not change until the computer is set up and restarted, so a client does not keep asking; `link_unreachable` when the computer has neither an address nor a relay nor a tunnel a phone could use, which may pass (a computer that started before its network), so a client asks again later |
| `preview.open` | `{port, keep_prefix?}` | `{port, base, path, url, ticket, expires_at, keep_prefix, listening}` — a link that shows a dev server on this computer's loopback through this door (`docs/PREVIEW.md`). `path` is `/preview/<port>/?divan_ticket=<ticket>`, and `url` is that path on `preview_host`, the hostname previews are served on and the panel never is (`https://` for a tunnel device, `http://<host>:<daemon port>` for any other); the panel's own host refuses `/preview/`. Good once, for ten minutes, for the asking device and through the door it uses (a tunnel device's only through the tunnel). Opening it sets an HttpOnly cookie for `/preview/<port>/`, twelve hours, that every later request and WebSocket of the preview is let in by; revoking the device ends it. `keep_prefix: true` asks the dev server for `/preview/<port>/<path>` unchanged (a server started with that base path) rather than `/<path>`. `listening` is whether anything answers on the port now. A port outside `preview_ports` is `forbidden`; no `preview_host` configured is `previews_off` |
| `lang.get` | `{lang, names?}` | `{lang, packs: {name: data}}` — the language pack a client reads its words of another language from (the repository holds English only; the packs live on the computer, `$DIVAN_LANG_DIR` or `<DIVAN_HOME>/lang`, see `daemon/divan/lang.py`). `names` lists packs such as `app/tts-words` or `web/steps`; without it every pack under `app/` and `web/` is sent. Only those two areas are served, and a name outside them is refused. A pack the computer does not have is left out, so a computer with no pack answers `packs: {}`: a client that has no pack stays in English, and one that already holds a pack from another computer keeps it (an empty answer never replaces a pack) |
| `brand.get` | `{have?}` | `{version, brand, assets}` — the computer's white-label brand pack, if it has one (`$DIVAN_BRAND_DIR`, else `<DIVAN_HOME>/brand`, else the machine's shared `/Users/Shared/divan/brand`; see `daemon/divan/brand.py` and [BRANDING.md](BRANDING.md)). `brand` holds `name?`, `short_name?`, `tagline?`, `tokens?: {light?, dark?: {token: colour}}`, `fonts?: {ui?, mono?: {weight: ref}}`, `icons?: {name: ref}` and `logo?: {mark?, favicon?: ref}`; every `ref` (`font:ui-400`, `icon:search`, `logo:mark`) is a key of `assets`, whose values are `data:` URIs (fonts up to 512 KB, icons 32 KB, logos 256 KB, 2 MB in all). Values the daemon does not understand are left out one by one. `version` is a hash of the whole pack; a client that sends the `have` it holds gets an empty `brand` back while it is still current. A computer with no pack answers `{version: "", brand: {}, assets: {}}`: a client that has no brand draws Divan's own, and one that keeps a brand from another computer, or from the last launch, keeps it (an empty answer never replaces a brand) |
| `group.list` / `group.create {name}` / `group.rename {group_id,name}` / `group.delete {group_id}` | | |
| `chat.list` | `{include_archived?, archived_limit?}` | `{chats, groups, agent_marks, project_marks, people}`. With `include_archived`, only the newest `archived_limit` archived chats come (100 when not given, all with `null`); the rest are paged with `chat.archived`. A chat carries `project_id` and `project`: the product it is work on and that product's name, filed by this computer from the folders its agent's recent tool calls were in — first by the folder it opened in, then for good by the first turn that works in a product — `""` when nothing claims it. `agent_marks` is `{agent id: {glyph, color, label}}`; `project_marks` is `{project id: {image, label}}`, `image` a PNG data URI from `<data home>/project-icons/<slug>.png`, for each listed chat's product that has one. A row wears its product's picture, else its agent's mark, else its tool's icon. It is read-only: `group_id` is where a person files a chat, and outranks it |
| `chat.archived` | `{before?, limit?}` | `{chats, more, agent_marks, project_marks}`: one page of the archive, newest first, older than `before` (an `updated_at`); `limit` 10 by default, at most 50 |
| `chat.create` | `{provider, model?, effort?, perm_mode?, cwd?, group_id?, title?, max_turns?, max_budget_usd?, pool_pinned?}` | chat. An omitted `cwd` is the computer's default folder (`host.default_cwd`); other omitted fields take the first thing the tool offers — except `perm_mode` on a chat with an `agent_id`, which defaults to `bypass`: an agent is work handed over, and a delegated turn that stops on the first prompt has been stopped rather than delegated. Sending `perm_mode` still decides it; this is only what happens when nobody does. On a socket whose `hello` gave a `device_name` other than the app's (a script, an agent on another computer) the chat opens archived with `background` set, and that script's messages keep it there; an approval or a person's message brings it to the list |
| `chat.get` | `{chat_id, since_seq?, before_seq?, limit?}` | `{chat, events, pending_approvals, busy, more, truncated}` — `events` are shaped like the envelope's events (`{event, chat_id, seq, data, ts}`). At most `limit` (500) at a time, and **which end** depends on the ask: `since_seq: 0` is a cold open and is answered from the *tail*, with `truncated: true` when there is older history above it; a `since_seq` is a catch-up and is answered forward, with `more: true` while events remain. A client that stops on `more` leaves a hole in its own timeline — the live feed only ever appends — so it asks again from the last seq it got until `more` is false. `before_seq` reads back instead: the `limit` events just above that seq, oldest first, with `truncated: true` while older history remains — how a client that opened on a short tail gets the rest. A daemon from before this ignores the field and answers with the tail again, so a client takes from the page only what is above what it holds |
| `chat.update` | `{chat_id, ...fields}` | chat (changing model/perm/cwd rebuilds the provider; the resume id survives; an explicit `perm_mode` not offered by the destination tool is `unknown_perm_mode`, and a tool switch without `perm_mode` maps the chat's mode to one on the destination tool that allows no more) |
| `chat.delete` | `{chat_id}` | –; `no_chat` if the id does not identify a stored chat. Removes only that chat's uploads and generated views with no remaining chat references |
| `chat.send` | `{chat_id, text, attachments?: [{path, kind?, transcript?}], client_id?, from_chat?}` | `{accepted, queued, client_id?}` — if a turn is running the message is queued (`queued: true`) and runs in order once the turn ends; `chat.interrupt` empties the queue. A full queue (20) returns `error: busy`. `client_id` is the sender's own name for the message (the phone's outbox resends until it hears this answer; the web panel keeps the same id, created chat and uploaded references for a failed draft's retry across reloads, and clears that draft only after `accepted: true`; browser files not yet uploaded need reselection after reload): it is written into the `message.user` event, and a second `chat.send` with an id already accepted for that chat runs nothing and gets the first answer again — claimed before asynchronous routing and stored in a durable delivery ledger with a unique `(chat_id, client_id)` key. The ledger retains the acknowledgement across restarts without a history lookback limit. An idle send validates its provider and recap before admission: a failure returns `delivery_failed` without publishing `message.user` or reserving its ID, so older phones retain their Retry bubble and may retry the same ID after the cause is fixed. Once `message.user` commits, optional broadcast/title/status failures cannot revoke admission; the validated work starts once. A previously accepted queued or held message whose later preparation fails is retained as failed; all duplicate sends return `delivery_failed`, including after a lost acknowledgement or restart. Only a deliberate resend with a new ID can retry that accepted failure. Newer clients allocate that ID after `delivery_failed`, never for a transport error. Independent messages and restarts do not revive failed preparations; older unstarted messages are attempted in order, and a preparation failure does not block later messages. Failed holder reconciliation is retried on the next send before any request can run. Without one, every send is a new message, as before. `from_chat` marks a note from another agent's chat (`divan chat send --to X --from-chat Y`): the `message.user` event carries `from_chat` and `from_name` (that chat's agent, or its title), the screens fold it into one line, and the turn it starts sends no push whichever device carried it. An unknown sender is `no_chat`, the chat itself `same_chat` |
| `chat.interrupt` | `{chat_id}` | – |
| `chat.send_now` | `{chat_id, seq}` | `{ok, steered}` — run a queued user message (`message.user` with `queued: true` at `seq`) immediately: removes it from the queue, emits `message.delivery` (`state: "running"`), and either steers it into the running turn (`steered: true`) when the provider supports steering or stops the running turn and starts this message next while keeping the rest of the queue in order behind it (`steered: false`). `no_chat`, `not_queued` |
| `chat.seen` | `{chat_id}` | `{chat}` — somebody is looking at the chat, on any screen: `seen_at` is stamped and every screen gets a `chat.updated`, so the list's "finished, not seen" light goes out on the phone and the panel alike. Nothing is stamped or broadcast when nothing has ended since the last look. `updated_at` does not move. A `chat.send` from a device counts as a look too |
| `secret.put` | `{value, kind?}` | `{service, placeholder}` — keep a secret typed into the masked composer box directly in the login keychain (`rac-secret-<kind>-<hash>`, `kind` is `password` or `secret`, defaulting to `password`) and return only its placeholder for `chat.send`. Never logged and never an event; registered in `secret_values` at once so anything that later prints the value is blanked. `empty_secret` on an empty value, `keychain_refused` when the keychain refuses |
| `approval.respond` | `{chat_id, request_id, decision: allow \| allow_session \| deny \| cancel, response?}` | – |
| `limits.get` | `{fresh?}` | `{accounts: {<account_id>: [window, …]}}` — the last word on every plan. With `fresh`, every Claude sign-in is asked of the service first (at most once per three minutes each) |
| `pool.get` | `{provider?}` | `{settings, accounts}` — see *The account pool* |
| `pool.set` | any of `{enabled, threshold, thresholds, use_overage, overage_by_account, reserve, order, max_hops}` | `{settings, accounts}` — only the keys sent are changed |
| `ustabasi.list` | – | `{available, tickets, queue}` — a snapshot of the ustabasi ticket queue, if this computer runs one. `available: false` is the ordinary answer: most computers have no queue, which is not an error and not an empty one. A ticket carries `{id, title, status, stage, round, repo, branch, goal, done_criteria, escalation, verdict, notes, note_count, last_event, …timestamps}`; `status` is one of `queued running done blocked failed cancelled`, and `escalation` is what a stopped worker is waiting to be told (on a finished ticket, its closing report). `queue` is `{last_tick, paused_until}` — the supervisor stamps `last_tick` at the start of every tick, and a stale one means the queue is not running whatever the tickets say. Read-only, and read straight from that queue's own database |
| `ustabasi.add` | the spec `ustabasi add --json` takes: `{title, repo, base_branch?, card: {goal, done_criteria, …}}` | `{id}` — file a ticket in this computer's own queue, through its CLI, as another computer hands one over (`divan ticket forward`). `repo` goes through the path fence (`cwd_outside`, `no_such_folder`). `bad_card` when `card.done_criteria` is missing or empty, `forbidden` in demo mode, and nothing is filed; `ustabasi_refused` with the CLI's own words |
| `ustabasi.note` | `{id, text}` | `{ok, message}` — answer a ticket that stopped to ask. Runs the queue's own CLI: the note is appended, the escalation cleared and a blocked or failed ticket put back in front of the worker, which is that program's sequence to define rather than this one's to copy. The only write this daemon makes to that queue — starting work, cancelling it and editing a card all stay on the other side of that CLI. `error: ustabasi_refused` with the CLI's own words when it says no |
| `ustabasi.run` | `{id, cursor?}` | `{available, reason, run, events, cursor, reset, live, caught_up, size}` — what the agent on that ticket has printed, a page at a time. Every run writes the model's stream-json to a file that is hundreds of kilobytes long by the time a worker is done, so a first open (no cursor, or one naming another run) answers with the **end** of it and `reset: true`; every later call with the cursor it gave back answers with what has been appended since, and a poll that finds nothing is a couple of hundred bytes and an empty `events`. A page is capped in records **and** in bytes, and a reader that has fallen further behind than one page is moved up to the end with `reset: true` rather than made to read its way there. `cursor` is `<run directory name>:<byte offset>` and carries no path. `live` is a run that is still being written — the ticket is running and the queue has not written its exit code. `reason` is the silence, where there is one: `no_queue`, `no_ticket`, `never_run` (nobody has been handed this ticket yet), `no_log`; each answers the same shape, with no events, no cursor and `caught_up: true`. Read-only |
| `update.status` | `{refresh?}` | `{repo, auto, behind, ahead, busy, error, checked_at, local, running, restart_pending, remote, web, release, latest, last_update, blockers, restart_owed, running_commit}` — where this computer stands against `origin/main`. `refresh` costs a `git fetch`, so clients only send it when someone is looking; while an update is already running (`busy`), `refresh` returns the current state immediately without waiting on the update lock. `local` and `remote` are commits on disk and on `origin/main` (not version numbers: the package version is a constant and cannot tell two computers apart); `running` (and `running_commit`) is the commit the live daemon process started on, and `restart_pending` (and `restart_owed`) is true when disk or the virtual environment has moved ahead of the running process and a restart is still owed. `web` is the bundle the browser is being served (below). `blockers` is why an update cannot run right now, in words a phone can show — `already up to date`, `restart pending`, `detached HEAD`, `on branch <name>, not main`, `uncommitted changes`, `unpushed commits`, `a turn is running`. A commit that would not install is not among them: the fetch loop waits for a newer one, `error` says why, and `update.apply` still tries it |
| `daemon.status` | – | `{started_at, uptime_s, restarts, pending, draining, restart_owed, running_commit, last_restart, supervisor}` — what a restart would cost right now. `pending` is one row per chat holding work a stop would destroy: `{chat_id, busy, queued}`. `restart_owed` is true while staged code or dependencies on disk wait for the daemon to become idle and restart |
| `daemon.restart` | `{reason?, force?, timeout_s?}` | `{ok, draining, pending, deadline, reason, supervisor}` — stop, so the supervisor starts us again on whatever is on disk. **Drains first:** new `chat.send`s are accepted durably with `{accepted: true, queued: true, held: true, client_id?}` and run after restart or cancellation of the restart. Each held delivery is transferred individually; a preparation failure retains it for explicit retry. Turns in flight are allowed to finish, and only then does the process exit. Each chat's CLI is a child of this process, so killing it kills every turn mid-sentence — that is what the draining is for. When the deadline passes the restart is **abandoned**, not forced: `daemon.restarting {state: "cancelled"}` and the daemon carries on. `force` waives the waiting and only that. Refused with `no_supervisor` where nothing would bring the process back, unless `force` — doubt is not refusal, a platform this daemon cannot read goes ahead |
| `daemon.restart.cancel` | – | `{ok}` — changed your mind while it was still waiting |
| `term.open` | `{cols?, rows?, cwd?}` | `{term_id, pid, cwd, shell, cols, rows, created_at, attached}` — a real shell on this computer: the user's login shell (`$SHELL -l`) on a fresh pty, in `$HOME` unless `cwd` names a folder inside the allowed roots (`cwd_outside`, `no_such_folder`). Size defaults to 80×24, each side 1–1000 (`bad_size`). At most eight are open at once, every device together (`too_many_terms`). The opening socket is attached to it. See *Terminal* |
| `term.write` | `{term_id, data}` | `{written}` — `data` is text, typed as is: `"echo hi\n"`, `"\u0003"` for ^C. `no_term` for one that has ended or is not yours |
| `term.resize` | `{term_id, cols, rows}` | `{cols, rows}` — the pty's window size; the shell's foreground job gets `SIGWINCH` |
| `term.attach` | `{term_id}` | as `term.open` — this socket receives its output from now on. For a client that reconnected: a dropped socket's shells keep running for five minutes |
| `term.close` | `{term_id}` | `{term_id, ended}` — this socket lets go of it; the last one to let go ends it (`ended: true`): the shell and its foreground job are hung up, anything left in its process group is killed after a second, and the shell is reaped |
| `term.list` | – | `{terms: [{…as term.open, mine}], max}` — the open shells of the person asking; `mine` is whether this socket is attached |
| `ustabasi.list` | – | `{available, tickets, queue}` — the ticket queue on that computer, read-only, for the panel's second wall. `available: false` on a machine that does not run one, which is most of them. A ticket carries the queue's own row (`id, title, status, stage, round, repo, branch, created_at, updated_at, started_at, finished_at, goal, done_criteria, escalation, verdict, notes, note_count, last_event`) and three readings the queue does not store: `project` — the project the repository belongs to, by the same rule as a chat title's prefix; `round_started_at` — when the current round began, which is not `updated_at` and not `started_at`; and `git: {commits, subject} | null` — what the worker has committed on the branch, read from its worktree. All three are `null` where there is nothing to say, and the wall then shows nothing rather than a placeholder. `steps` is the fourth: the stage history read out of the events table, oldest first, each `{stage, round, at, ended_at?, outcome?, pid?, model?, account?, note?}` — `outcome` is `ok`, `rejected`, `blocked`, `failed`, `cancelled` or `stopped`, and the one step with no `ended_at` is the one running now. Absent keys are absent rather than null: a wall of twenty tickets carries a hundred of these. `base` is the branch the ticket lands on, and `from_branch` is any separate branch it started from (`""` otherwise). `priority` is the queue's own order (picked `ORDER BY priority, id`, lowest first; `null` from a queue that keeps none); `depends_on`, `wake_at` and `lane` are what the queue passes a queued ticket over for, and `queue` also carries `disk_low_since` (the disk gate holding every start) and `slots` (how many run at once), each `null` where there is nothing to say. A blocked ticket whose question Hermes still has — it went to a queue chat first and has not been handed to the owner — is listed as `status: running` with `held: true`, its `ask` and `escalation` kept, so no client counts it as waiting and a note still answers it; the board's card says `running` too. Handed over means the chat's turn about it ended otherwise than `[SILENT]` (or failed), it reached no chat, `ustabasi escalate`, or `chat_first_minutes` passed with it still blocked |
| `ustabasi.note` | `{id, text}` | `{ok, message}` — answer a ticket that stopped to ask a question. The one write, and it runs the queue's own CLI rather than touching its database: a note clears the escalation and puts the ticket back in the queue, and that sequence is the other program's to define. `ustabasi_refused` carries the CLI's own words |
| `ustabasi.notice_chat` | `{ticket, kind}` or `{id}` | `{chat_id}` — the Hermes chat a queue notification is put in, opened through `chat.create` the first time (one per ticket under its product; one general chat named after the queue for a project-less repo or no ticket). Asked by the queue's push before the banner leaves, so the banner carries `chat_id`. `null` for a kind that opens no chat (limit, reminder, last_call, digest, delivered). With `hidden: true` the push is held back: a blocked question goes to its chat quietly first, and it is the daemon that pushes once it is handed over; the queue's own `handed: true` (`ustabasi escalate`) is let through |
| `ustabasi.notifications` | `{after}` | `{available, items, last}` — what the queue sent that is the owner's, newest first, each item with the `chat` it was put in and `ts`, when it became the owner's. That is a question handed over to them (`ustabasi.list`), how a ticket filed from a chat in their list ended, and what the agent of a hidden queue chat could not settle without them. Nothing else is given at all: a question Hermes has or settled, a red CI told to the chat that filed the ticket, a limit pause, a reminder, a digest. `last` stays below what may still become theirs, so it arrives once it does; a client keeps the ids it has and sends `last` back as `after` |
| `ustabasi.run` | `{id, cursor?}` | `{available, reason, run, events, cursor, reset, live, caught_up, size}` — what the agent on that ticket has printed, a page at a time. Every run writes the model's stream-json to a file that is hundreds of kilobytes long by the time a worker is done, so a first open (no cursor, or one naming another run) answers with the **end** of it and `reset: true`; every later call with the cursor it gave back answers with what has been appended since, and a poll that finds nothing is a couple of hundred bytes and an empty `events`. A page is capped in records **and** in bytes, and a reader that has fallen further behind than one page is moved up to the end with `reset: true` rather than made to read its way there. `cursor` is `<run directory name>:<byte offset>` and carries no path. `live` is a run that is still being written — the ticket is running and the queue has not written its exit code. `reason` is the silence, where there is one: `no_queue`, `no_ticket`, `never_run` (nobody has been handed this ticket yet), `no_log`; each answers the same shape, with no events, no cursor and `caught_up: true`. Read-only |
| `update.apply` | `{force?}` | `{ok, error, pulled, web, restarting, revision}` — fast-forward onto `origin/main` **and** rebuild the panel; either half can be the only work there is. Never anything but a fast-forward, and never on a checkout with uncommitted or unpushed work — `force` waives only *waiting* (being behind, being idle), never somebody's work. A pull ends by asking the supervisor to restart the daemon, so the answer arrives before the socket drops and there is nothing to re-read afterwards; a panel-only rebuild restarts nothing |
| `divan.snapshot` | – | `{machine, os, os_version, daemon_version, at, door, projects, cards, unfiled, unfiled_project_id, agents, quota, queue}` — **everything this computer has to say about Divan, in one answer.** The phone is paired with several computers and the project is the context rather than the machine, so every Divan screen is every machine at once and has to ask all of them; asked project by project that is a dozen round trips per computer and a dozen waits on one that is asleep. `projects` is `divan.projects`' list, `cards` is the **open** board — every card outside `done`, since that column grows for ever and the counts already say how many are in it — and `agents` is one row per agent actually running (`{card_id, project_id, project, branch, title, executor, machine, status, detail, since, ustabasi_id}`); a card that stopped to ask is waiting on a person, not working, and is read as a card. `machine` is this computer's name, `at` is when the answer was true, and `quota` is `{enabled, accounts, blocked, spent, left, resets_at, unknown}` from the account pool: `left` is the share of a window the roomiest sign-in still has — not a number of turns, and `null` while nothing has ever been measured — and `resets_at` is when that goes back up, or when a spent machine starts work again. `unfiled` is the work no product has claimed — the cards the mirror could put on no board, whole, `done` ones included, because nobody has ever looked at them and the point of the list is that nothing the queue did goes unseen; `unfiled_project_id` is where to ask for that board. Neither is in `projects` and neither is in any count, because a strange folder is not a product. `queue` is `{available, last_tick, paused_until}`. The mirror runs first, as on `ustabasi.list`: a dashboard that read the board without it would draw a worker that finished at four in the morning as still running. Nothing here is merged or ranked — which machines a project lives on, and what a silent one's numbers are worth, is the client's to work out, because it is the only party that knows how long ago each machine answered `door` is whether this computer keeps a socket for the people of a shared Mac (`board_door` in its config.toml) and each project's `admins_only` is whether the company board tells them it is there; a client offers the switch for it only on a computer whose `door` is true, and only where the product is the computer's own (not a `company` copy). Absent on a daemon from before it |
| `divan.projects` | – | `{projects, unfiled, kinds, machine}` — every product, each with its branches and one line saying where it stands, and beside them the holding place, which is not one of them. A project carries `{id, name, slug, key, summary, kind, started_at, stage, repos, archived, hidden, branches, counts, running, waiting, summary_line, milestones}`; `name` is what a screen says and `slug` is what two machines match the same product by, so they are not always the same word — this product is called Divan and is matched as `divan`. `summary` is what it is *for*, in a sentence or two; `kind` is what sort of thing it is (`app`, `web`, `library`, `client-work`, `research`… an open set, as the branch kinds are); `started_at` is the day the product began, which has nothing to do with `created_at`, the moment the row was written; `stage` is where it is in its life — `idea`, `build`, `beta`, `live`, `growth` — which is the one fact about a product no counter on the machine can work out, because a repository with three commits a day can be a dead experiment. All four are empty on a product nobody has said them about. `milestones` is its own history, oldest first: `{id, at, title, note, kind}` with `kind` one of `start`, `live`, `target` or nothing, and a date in the future is a promise rather than an error. `kinds` is the vocabulary a client offers for `kind` — a list of suggestions and not a fence, sent from here so that one computer's suggestions are every client's. `repos` is a list because a product is a product and not a folder — isghocam owns its site and its API — and `counts` is its cards per column. `summary_line` is counted, never guessed: `2 running · 1 waiting on you · 5 queued`, with everything that is zero left out, and `nothing running` when all of it is. `waiting` is the dashboard's real number — an agent that stopped to ask, one that was turned down, and every card whose executor is a person. A branch carries `{id, kind, name, summary, summary_at, cards, open}`; `summary` is empty until that branch has a source connected, and a branch with nothing to say says nothing rather than a placeholder number |
| `divan.project.create` | `{name, repos?, branches?, kind?, purpose?, summary?, started_at?, slug?}` | the project, as `divan.projects` lists one. **The only request that writes a row into `projects`** — nothing derives a product from a folder, which is what the mirror used to do. `branches` names kinds beyond the default five, so a product with a support desk gets a support branch without a migration. `kind`, `purpose` (`summary` says the same thing) and `started_at` are what the product is, what it is for and when it began; `started_at` is a date a person writes — `2026-03-01`, `2026-03`, `2026`, an ISO moment or a timestamp — and one nobody can read is refused rather than dropped. `slug` is the cross-machine key and defaults to the name, slugged; give it where the visible name has moved away from the checkout every machine knows the product by. Every path in `repos` goes through the same fence a chat's `cwd` does — inside an allowed root, outside every denied path, and a folder that exists — because a repository is where an autonomous coding agent gets started with a shell: `cwd_outside` or `no_such_folder`. `bad_project` on an empty name, a name this computer already has, the reserved name `unfiled`, or a date nobody can read |
| `divan.project.update` | `{project_id \| project, name?, kind?, purpose? \| summary?, started_at?, stage?, repos?, sort?, archived?, key?, admins_only?}` | the project, as `divan.projects` lists one. The other half of the entrance: there is no project form in either client and none is planned beyond the one switch below, so a product is created and changed by saying so to the agent in a chat, which reaches these two requests from a shell (`divan project create \| update`). Hence `project`, which takes an id, a slug or the name on the screen, and hence a field this does not know coming back as `bad_project` **naming the fields it does** rather than being ignored — a conversational entrance cannot afford a silent no-op. Only what is sent is written: `purpose: ""` clears a purpose and no `purpose` leaves it alone. `repos` **replaces** the list and every path in it goes through the fence. `slug` is not writable: it is what two computers fold one product under, so a rename moves the name and leaves the key. `archived` takes a product off the board without deleting it. `admins_only` is the product's audience on the company board: set, only the admin and `board_admins` are told it exists (see *The company board*); every project carries it as a boolean, false until set, and only a boolean sets it (`bad_project` on anything else, since it fails open). It is the admin's to change and is refused with `bad_project` on a person's daemon (`board_home` set, or a user of the people's group), whatever the product; it is the one switch the panel and the phone draw, on the product's page, on a computer whose `divan.snapshot` says `door`. `key` is the product's short key its cards are numbered with on the company board (`DIV` in `DIV-12`): 2 to 6 capitals or digits (lower case is raised), unique — a key another product has is `bad_project`. Changing it renames every card's `ref` at once and keeps their numbers. The holding place is not a project and refuses all of it. `no_such_project`, `bad_project`, `company_project` (a company product on a person's daemon, see *The company board*), `cwd_outside`, `no_such_folder` |
| `divan.project.milestones` | `{project_id \| project, set?}` | `{project_id, milestones}` — **what has happened to a product, dated, and what is promised next.** A read without `set`; with it, the whole history at once, replacing whatever was there. Whole rather than one at a time because of how a history is actually made: it is read off the repositories a product owns — the first commit, the first tag, the deploy that put it in front of somebody — and read again whenever anything changes, so appending would mean a duplicate line for every re-reading. `set: []` empties it. Each row is `{at, title, note?, kind?}`: `at` is a date a person writes, as `started_at` is; `kind` is `start`, `live`, `target` or nothing, and a date in the future is the point of `target` — what is promised sits on the same line as what happened, because a page that split them would have to decide which list "next" was in. `no_such_project`, `bad_milestone` |
| `divan.board` | `{project_id}` | `{project, branches, columns}` — one project's board. `columns` is keyed by `ice_box`, `queued`, `in_progress`, `done`, each an array **in the order somebody put it in**: `position` is 0..n-1 with no gaps, and the order of `queued` is the only planning this product has. The cards here carry the human face and the marks (`executor`, `machine`, `agent_status`, `ustabasi_id`) and **not** the agent face — `divan.card.get` is where that lives. Every card in every `divan.*` answer also carries the company board's marks (see *The company board*): `seq`, `ref`, `assignee`, `priority`, `labels`, `created_by`, `request_ref`, `request_of`, `ticket_title`. `no_such_project` |
| `divan.card.create` | `{project_id, title, summary?, branch?, column?, executor?, machine?, repo?, agent?}` | the card. Everything but `project_id` and `title` is optional, which is the point: a card written down mid-conversation is a line, and it lands in `ice_box`, which starts nothing. `branch` defaults to `engineering`, `machine` to this computer, `repo` to the product's first. A `repo` sent here goes through the path fence, as `divan.project.create`'s do: `cwd_outside` or `no_such_folder`. `agent` is `{goal?, done_criteria?, verify_cmd?, constraints?, paths?, notes?}` and may be left out entirely. `bad_card` on a missing title, a column or branch that does not exist, or an executor that is not one of the four |
| `divan.card.move` | `{card_id, column, position?}` | `{card, error, code}` — **the only request that writes a column.** `position` is the index in the target column *after* the card has left where it was: `0` is the top, past the end is the bottom, and omitting it means the bottom of a column the card is arriving in and no move at all within the one it is already in. Moving into `in_progress` on the `coding_agent` executor is what starts work — the card is filed as an ustabasi ticket and its number comes back as `ustabasi_id`. The repository the ticket would be filed against is checked against the allowed roots once more here, on the way out: the handlers fence a path on the way in, and what leaves through this door starts a shell in that directory. That half can fail on its own (no queue on this computer, no repository on the product, one outside the roots, the CLI saying no) and then `error` carries the reason **and the move still stands**: a card that springs back under your thumb is worse than a card with a red line on it. `code` is `null`; it is kept for a refusal a client could put right by asking, and none is left. Only a change of column into `in_progress` files a card: moving one up or down within it does not, also when the card became the agent's while it was there. A filing that failed is tried again by sending the same move again. A card that already has a `ustabasi_id` is never filed twice, and filings are serialised, so two devices dragging one card at the same moment start one worker rather than two. A mirror poll that lands between the queue writing the ticket and the number being written back imports that ticket as a card of its own; that card is folded into the one that was dragged rather than left beside it, so there is never more than one card per ticket. `bad_move` |
| `divan.card.update` | `{card_id, title?, summary?, repo?, machine?, agent?}` | the card. Only what is sent is touched, and `agent` takes the same six fields `divan.card.create` does. This is where a card that was written down as one line grows an agent face — a goal, done criteria, a test — some time after the line. It cannot write a `column`, an `executor` or anything the mirror owns: each of those has a request of its own, and a field writable from two places is how a status update ends up dragging a card. A `repo` goes through the path fence here too. `no_such_card`, `bad_card`, `cwd_outside`, `no_such_folder` |
| `divan.card.executor` | `{card_id, executor, machine?}` | the card. One of `coding_agent`, `branch_agent`, `assistant`, `human`, or `null` to clear it — clearing is a value and not an omission, because a card whose agent was the wrong guess goes back to having none rather than to having a person. `machine` is only written when sent, so setting an executor twice does not forget which computer it was set on. `bad_executor` |
| `divan.card.get` | `{card_id, cursor?}` | `{card, project, ticket, run, usage}` — one card with **both faces**: `card.agent` is `{goal, done_criteria, verify_cmd, constraints, paths, notes}` beside the human face's `title` and `summary`. `ticket` and `run` are the live half and are `null` on a card no coding ticket was filed for; where there is one, `ticket` is that ticket as `ustabasi.list` reports it and `run` is a page of what the worker has printed, paged by `cursor` exactly as `ustabasi.run` describes. `usage` is what the ticket's runs took and used, read off each run's own directory: `{runs, active_seconds, tokens, cost_usd, cost_basis, unreported}`, where `runs` is one `{run, stage, round, started_at, ended_at, live, model, tokens, cost_usd}` per run, oldest first, timed from the run's start to its exit code and never from the ticket's age; `tokens` is `{input, output, cache_read, cache_write}`. A session resumed by a later round reports totals, so each run is worth only what it added. `null` means nobody reported it and is not zero: a run still going has `ended_at: null` and no figures until its closing line. `cost_basis` is `estimate` where no API key was behind the session — the list price of the tokens on a subscription, which nobody was charged — `api` where one was, `mixed`, or `null`. `usage` itself is `null` on a ticket with no run on disk. `no_such_card` |
| `board.snapshot` | `{since?}` | `{rev, home, you, admin, people, projects, items, sprints, meetings, open_items}`, or `{rev, same: true}` when `since` is the `rev` the board is at — **the company board, in one answer**, read by everyone who shares this computer's board (see *The company board*). `rev` is a number that changes on every write to the board, the queue mirror's and the production requests' included, and when the people change; a client keeps the last one and sends it back as `since`, so a board polled every few seconds costs a few bytes until something moves. `home` is the name of the computer the board lives on; `you` is the caller as `{key, name, admin}`; `admin` is `{key, name}`, the person who answers the agent and decides requests; `people` is everyone the board names, `{key, name}`, admin first: config.toml's people and everyone with a socket of their own through the door (see below), then anyone a card names. `sprints` is every product's sprints, newest first, `{id, project_id, seq, name, goal, state, start_at, end_at, done, doing, total, carried, started_at, closed_at}`: `state` is `planned`, `active` (at most one per product) or `closed`; `done`, `doing` and `total` count its cards (epics not counted) now, and on a closed sprint what it ended with, `carried` being how many moved on. `meetings` is every product's meetings, latest first, `{id, project_id, title, at, sprint_id, attendees, points, decisions, created_by, created_at, updated_at}`: `attendees` people's keys, a point `{id, text, done, who}` and a decision `{id, text, item_id}`, `item_id` the card it became or `""`. `open_items` is what each product is still waiting on and not done, `{id, project_id, title, state, owner}`. `projects` is every product as `{id, key, name, slug, summary, kind, sort, stage, started_at, hidden, repos}`, and last the holding place with `hidden: true`, where a request whose repository no product owns waits. `repos` are the **names** of its repositories, never their paths: a repository checked out right in the folder production requests are read against (`<projects>/<name>`, see *Production requests*) is `name`, the name the company's mirror of it carries; anything else has none. `items` is every card on them the caller may read — a production request, and a ticket filed for one, only for the admin and the person who sent it, and any other card in the holding place only for the admin — with `done` reaching back 30 days, as on `divan.snapshot`. An item is `{id, ref, seq, project_id, title, column, position, priority, labels, assignee, created_by, status, ticket, asking, waiting_approval, request_state, cancelled, created_at, updated_at, moved_at, kind, epic_id, parent_id, sprint_id, rank, start_at, due_at}`: `kind` is `epic`, `story`, `task` (the default, and every card the queue mirror makes), `bug` or `subtask`; `epic_id` the epic it belongs to and `parent_id` the card a subtask belongs to (`""` for none); `sprint_id` the sprint it is planned into, `""` for the backlog; `rank` its place in that list (`null` until somebody places it: the unplaced come first, newest on top, then the placed in `rank` order); `start_at`/`due_at` the days it spans on the roadmap, `null` when nobody said. An epic also carries `progress`, `{done, total}` of its cards over the whole board; `ref` is `KEY-seq`; `assignee` is `{kind: "agent"}`, `{kind: "person", key, name}` or `null` for nobody; `status` is the agent's (`agent_status`, `null` on a person's card) and `ticket` its queue number; `asking` is `status == "asking"`; `waiting_approval` is a request that is `new` or `approved` and has no ticket yet; `request_state` is a request's state (`null` on any other card); `cancelled` is a cancelled ticket or a rejected request, drawn folded away with the cancelled ones. Runs the queue mirror at most every 5 seconds and reads the production requests at most every 15 seconds before it answers, so an agent's card moves with nothing open but the board; neither can fail the read |
| `board.item.get` | `{item_id}` | `{item, summary, ticket_title, agent, question, request, activity}` — one item, opened. `item` as `board.snapshot` lists it; `summary` is the description, two or three sentences. `ticket_title` is an English title an older client wrote for its ticket, `""` where nobody did; nothing is filed with it any more (see *Language* below). `agent` is `{goal, done_criteria}` on the agent's items and `null` on a person's. `question` is `{text, since}` while the agent is asking and `null` otherwise. `request` is the production request the item is, `{ref, person, id, repo, branch, title, what_and_why, preview_note, state, note, ticket, commit, digest}` — the person's own words, as plain text, `commit` the tip commit of its bundle, and `digest`, what names the request as it was read (`board.request.decide`) — and `null` on any other item. `activity` is what happened to it, **oldest first, the newest 100**: entries `{id, at, kind, who, data}`, `who` a person's key (`""` for the queue and the mirror) and `data` values, never a sentence: `created` `{column}`, `moved` `{from, to}`, `assignee` `{from, to}` (each `{kind, key?}`), `priority` `{from, to}`, `labels` `{from, to}`, `comment` `{text}`, `answer` `{text}`, `request` `{state, note, ticket}`, and on the agent's items `step` — one step of its ticket as `ustabasi.list` reports `steps` (`{stage, round, at, ended_at?, outcome?, note?, model?, account?}`), read off the queue when asked and never copied. `no_such_item`, `not_allowed` |
| `board.item.create` | `{project_id, title, summary?, ticket_title?, assignee?: {kind: person \| agent, key?}, priority?, labels?, column?, kind?, epic_id?, parent_id?, sprint_id?, start_at?, due_at?}` | `{item}` — an item, for a person (`key` of who has it, or none for nobody yet) or for the agent (the coding queue: `executor` `coding_agent`); no `assignee` is a person's item nobody has. Anyone may create one; an item created by anybody but the admin **lands in `ice_box`** whatever `column` says. `priority` is `urgent`, `high`, `medium`, `low` or `none` (the default); `labels` at most 5 short words of at most 24 characters. `key` is one of the people (`no_person` otherwise, see *People*). `title` and `summary` may be in any language; `ticket_title` (at most 160 characters) is kept for older clients that still send one and is not filed with. It takes the product's next number. Creating never files a ticket: moving the agent's item into `in_progress` does. `no_such_project` (also the holding place, or an archived product), `bad_card`, `no_person`, `rate_limited` |
| `board.item.update` | `{item_id, title?, summary?, ticket_title?, assignee?, priority?, labels?, kind?, epic_id?, parent_id?, sprint_id?, start_at?, due_at?}` | `{item}` — only what is sent is touched. The planning marks are checked together: an epic has no epic, parent or sprint (and stays an epic while cards are in it); only a subtask has a parent, and it must (a story, task or bug of the same product); an epic and a sprint are of the same product, and a closed sprint takes nothing; `start_at`/`due_at` are dates as `divan.project.update` reads them. A change of kind, epic, parent or sprint is an event (`kind`, `epic`, `parent`, `sprint`, each `{from, to}`) (`ticket_title: ""` clears it, and writing one does not rename a ticket already filed); a change of assignee, priority or labels is an event in its activity. An item with a ticket in the queue stays the agent's (`bad_card`). An item handed to the agent by anybody but the admin goes to the top of `ice_box` in the same write, with a `moved` event, whatever column it was in; the admin's stays where it is, and is filed when it is next moved into `in_progress` from another column. `no_such_item`, `not_allowed`, `bad_card`, `no_person` for a new assignee who is not one of the people, `rate_limited` |
| `board.item.move` | `{item_id, column, position?}` | `{item, error}` — `divan.card.move` on the company board: the same `Board.move`, positions as there, and the same filing rule — the agent's item into `in_progress` is filed with the queue (or, already filed, asked for next), and that half failing leaves the move standing and says why in `error`. Only a change of column files it, never a new place within `in_progress`. A move to another column is a `moved` event. `no_such_item`, `not_allowed`, `bad_move`, `rate_limited` |
| `board.comment` | `{item_id, text}` | `{event}` — a comment under an item, by the caller: anyone who may read the item may comment, the agent's included. At most 600 characters; more is cut. An item keeps its newest 50 comments. `no_such_item`, `not_allowed`, `bad_card` on an empty one, `rate_limited` |
| `board.answer` | `{item_id, text}` | `{item, event}` — the admin answers the agent on an item whose ticket is asking: the queue's own note (`ustabasi.note`), then an `answer` event. Whether it is asking is read off the queue at that moment, not off the last board read. `not_asking` when it is not (or the item has no ticket), `ustabasi_refused` with the queue's words, `no_such_item`, `not_allowed`, `bad_card` on an empty one, `rate_limited` |
| `board.request.decide` | `{item_id, decision: approve \| reject, note?, digest?}` | `{item}` — the admin approves or rejects the production request an item is, by running `divan-people requests approve ID [--note NOTE] --digest D` or `reject ID --note NOTE` from this daemon's checkout (120 s at most), then reading the requests at once so the card moves now and its `request` event names who decided. `digest` is the one `board.item.get` gave with the request (without it, the one of the daemon's last read): the tool refuses an approval when request.json or the bundle has changed since, so what is approved is what was shown. An approval files the ticket from the request's branch and that ticket becomes this item's; a rejection needs a `note` and moves the item to `done`. `request_refused` carries the tool's own words when it says no; `bad_card` on an item that is not a request, another decision, or a rejection with no note; `no_such_item`, `not_allowed`, `rate_limited` |
| `board.item.plan` | `{item_id, sprint_id, before?}` | `{item}` — the backlog's drag: the item into a sprint, or the backlog (`sprint_id` `""`), in front of the item `before` there or last; every item of that list is given its `rank` again. A change of sprint is a `sprint` event. By the right to move it. An epic is never planned into a sprint (`bad_card`). `no_such_item`, `not_allowed`, `bad_card`, `rate_limited` |
| `board.sprint.create` | `{project_id, name?, goal?, start_at?, end_at?}` | `{sprint}` — a planned sprint, as `sprints` lists one. Unnamed it is "Sprint N"; undated it starts where the product's last sprint ends and lasts 14 days. Sprints are the admin's (`not_allowed`). `no_such_project`, `bad_sprint`, `rate_limited` |
| `board.sprint.update` | `{sprint_id, name?, goal?, start_at?, end_at?}` | `{sprint}` — only what is sent. The admin's. `no_such_sprint`, `bad_sprint` |
| `board.sprint.start` | `{sprint_id}` | `{sprint}` — a planned sprint becomes the product's active one; `bad_sprint` while another is active. The admin's. `no_such_sprint` |
| `board.sprint.complete` | `{sprint_id, to?}` | `{sprint}` — the active sprint closes. Its done cards stay in it; every other card that is not cancelled moves to `to`, a planned sprint of the same product, or to the backlog, each with a `sprint` event; the sprint keeps how many were done and how many moved on. The admin's. `no_such_sprint`, `bad_sprint` |
| `board.sprint.delete` | `{sprint_id}` | `{}` — a planned sprint is removed and its cards go back to the backlog. The admin's. `no_such_sprint`, `bad_sprint` |
| `board.meeting.create` | `{project_id, title, at?, sprint_id?, attendees?}` | `{meeting}` — a meeting on a product, as `meetings` lists one, by the caller; anyone may write one. `attendees` are people's keys (`no_person`). `no_such_project`, `bad_meeting`, `rate_limited` |
| `board.meeting.update` | `{meeting_id, title?, at?, sprint_id?, attendees?}` | `{meeting}` — only what is sent. A meeting is changed by the admin, whoever wrote it and the people at it (`not_allowed`). `no_such_meeting`, `bad_meeting`, `no_person` |
| `board.meeting.entry` | `{meeting_id, list: points \| decisions, op: add \| update \| remove, entry_id?, text?, done?, who?}` | `{meeting}` — one talking point or decision added, changed or removed (`entry_id` names it for the last two). A point has `done` and `who` (a person's key); text is at most 300 characters and a meeting has at most 100 of each. Same rights as `board.meeting.update`. `no_such_meeting`, `bad_meeting`, `no_person` |
| `board.meeting.card` | `{meeting_id, entry_id, ticket_title?}` | `{meeting, item}` — a decision becomes a person's item in `ice_box` on the meeting's product, its text the title, and the decision's `item_id` says which. Once per decision. Same rights as `board.meeting.update`. `no_such_meeting`, `bad_meeting`, `bad_card` |
| `board.meeting.delete` | `{meeting_id}` | `{}` — same rights as `board.meeting.update`. `no_such_meeting` |
| `board.people` | `{}` | `{you, people}` — the people of this Divan who have one of their own to read what is shared with them, `{key, name}`: the admin first, then everyone with a socket through the door; not whoever a card names. `you` is the caller's key. Who can be in a meeting recorded in a panel and be sent its minutes (*HTTP: meetings*) |
| `board.minutes.share` | `{to, minutes}` | `{shared}` — a meeting's minutes (`GET /meeting/get`'s `title`, `summary` and `decisions`, and `{id, started_at, seconds, language, participants}`) from the caller for each of `to`, keys from `board.people` (at most 32, never the caller). Every field is checked and cut to size first (a title of 120 characters, a summary and decisions of 20,000 each, times and lengths a computer can write down); minutes with no id or no summary are `bad_minutes`. Kept for each person 30 days, their newest 200. `bad_minutes`, `no_person` |
| `board.minutes.inbox` | `{since?}` | `{minutes}` — what was shared with the caller after `since` (a `seq` they hold, 0 for all), at most 20, oldest first: `{seq, from: {key, name}, minutes}` |

A record in `ustabasi.run`'s `events` is one block of the stream, by `k`:

| `k` | what it is |
|---|---|
| `text` | what the agent said |
| `thinking` | what it thought. Usually empty — the block is a signature and nothing else — and an empty one is not worth drawing |
| `tool` | a call: `{id, name, input}`. Every string in `input` is cut to a line's worth, and the whole again, so a file being written does not travel twice |
| `result` | what the call answered: `{id, text, error}`, cut to a couple of thousand characters |
| `done` | the run's own closing line: `{error, subtype, duration_ms, cost, output_tokens}` |
| `system` / `other` | a hook firing, a rate-limit warning, a line that was not JSON. Forty bytes each and nothing to read; they travel so that what is worth drawing is the client's decision and not this end's, and they are not counted against the page's record budget |

`clipped: true` on any of them means this end cut it.

`release` is what this computer calls itself, derived from tags rather than
declared: `{version, tag, distance, dirty, commit}`. `version` is `v0.2.0` on a
release and `v0.2.0+7` seven commits past one — a machine following `main`
between releases says so instead of rounding down to the last tag. `null`
before the repository's first tag, and on a copied install with no git.
`latest` is the newest tag reachable from `origin/main`, so one fetch answers
both "which commit" and "which version".

`last_update` is the last time this computer actually moved:
`{at, from, to, version, subject, pulled, web, upgraded, error}`, read off disk
because the process that did it has since been restarted. `upgraded` lists the
dependencies moved to newer releases on the same commit (`name==version`): once
a day the agent SDK, which carries the Claude CLI, goes to its newest release
that is a day old. `null` on a computer that has
never updated itself.

Updates validate an isolated source checkout before fast-forwarding. Dependency
changes are installed and imported in a separate copy of the virtual environment;
the previous environment is retained beside it as `.venv-previous-*` for recovery.
The checkout's branch, commit and working tree are checked again before activation.
An activation failure uses a non-destructive rollback; if concurrent edits prevent
that rollback, the error says so and those edits are kept.

`daemon.status.supervisor` describes restart after a clean exit. For systemd,
only `Restart=always` and `Restart=on-success` satisfy that contract. Other modes
return `supervised: false` with an explanation in `detail`, shown by the panel.

`host.info` carries three more that describe the process rather than the code:
`started_at` (when this daemon came up), `restarts` (how many times it ever
has — a restart is the one event a daemon cannot watch itself have, so it is
counted on the way back in), and `last_update`. It also carries `total_chats`
and `total_cost_usd` across every chat in the database, archived or not, so a
summary screen need not page through the archive to count them.

`web`, on `update.status` and inside `host.info`'s `update`:

| field | meaning |
|---|---|
| `built` | a panel exists in `daemon/divan/webui/` at all |
| `stale` | **three-valued.** `false` — built from the commit that is checked out, or from one after which `web/` never moved. `true` — `web/` has moved since. `null` — the bundle carries no stamp and cannot be placed, which is not the same as current and is treated as work to do |
| `sha` / `built_at` | the commit it was built from, and when |
| `npm` | whether this computer could rebuild it. Without Node it cannot, and `update.apply` will not pretend otherwise |
| `reason` | why it is stale or unplaceable, in one line |

The panel is build output and is not in git, while the daemon is an editable
install and therefore updates with a pull. Left alone they come apart, invisibly,
on exactly the machine nobody sits in front of — hence the stamp, and hence one
button for both.

### Chat model settings and limits

Each model row in `host.models` can include `efforts` and `default_effort`.
An empty `efforts` list means no effort parameter. A missing list falls back
to the provider's list for older catalogs. On create, or a model/provider
change, omitted effort uses the model's declared default, then `high` if
supported, then its first level. A valid existing effort survives a model
change. Models without effort levels ignore a supplied effort, including the
hidden values sent by older clients. Other explicit unsupported levels return
`unknown_effort`; unknown models return `unknown_model`. Resident home and run
chats normalize saved choices to the current catalog before creating a chat.
Unrelated updates do not revalidate old stored models
or efforts, including full settings payloads that repeat the saved selection.
Changing provider, model or effort validates the resulting selection against
the current catalog before saving any fields.

`ranked` and `top` order a tool's models for a picker, so that every client
draws the same one; `older_models`, rows shaped like `models`, are older
versions offered only under More. `ranked` holds model ids strongest first,
over `models` and `older_models` together: the tool's
families in strength order, and within a family the newest first (for Gemini,
then the deeper thinking level). `top` holds the first of each of the four
strongest families. A picker shows a tool as one group: `top` (plus the chat's
own model when it is not among them), then a More row opening every model in
`ranked` order, followed by any model `ranked` leaves out in `models` order.
A tool with no `logged_in` account in `account.list` is left out of the
picker, and of New chat's choice of tool, unless the chat or setting is on
that tool or no tool has one. No event says a sign-in changed, so a client
asks `account.list` again as such a picker opens; lists that overlap are
answered from one round of checks.
`models` itself keeps its order: its first row is what a new chat opens on.
A catalog without `top`, or with an empty one, is shown from its first four
models. Claude's `older_models` are the older versions of its aliased
families its CLI still ranks, by their dated id (`claude-opus-4-8`); a chat
can be pinned to one, and `chat.create` and `chat.update` accept them like any
model. A client that does not read the field sees `models` as it always was.

`max_turns` and `max_budget_usd` are Claude-only limits for each provider
request, not cumulative chat limits. Turns must be a positive integer and the
budget a positive finite number (`invalid_limit` otherwise). `null` clears a
limit. Setting or changing a non-null limit for Codex or Gemini returns
`unsupported_limits` before any changes are saved. An older client may echo
unchanged saved Codex caps on an unrelated update: valid numeric values equal
to the stored values are ignored, including integer or float budget values.
Boolean values and float turn counts are not accepted as echoes. This exception
also applies to unchanged caps echoed while switching from Claude to Codex;
those inherited values are cleared. Switching tools clears inherited caps
unless new, supported caps are explicitly supplied. Existing Codex rows may
retain old caps on unrelated updates; these are not enforced.

Automatic titles and recaps use the chat's provider and account (Haiku for
Claude, the selected model at low reasoning effort for Codex; Gemini chats get
neither, and keep the title their first message gave them). Blocked and
metered sign-ins skip automatic auxiliary calls. At most two title
or recap jobs run concurrently. They read bounded opening/latest message
samples and the prior recap, not the complete conversation.

## The Divan board

The daemon owns how work is arranged; the ustabasi queue stays the thing that
does coding work. Four tables in the daemon's own database hold it.

**Projects are products, not folders.** isghocam is a product, and its
repository is a detail of its engineering branch — it may have several, or none
at all. So `repos` is a list on the project rather than the project being one
path. Beside them it says what kind of thing it is, what it is for and when it
began, and none of that is required: the products that predate those fields keep
working with them empty.

**A product exists because somebody said it does.** `divan.project.create` is the
only thing on the computer that writes a row into that table, and
`divan.project.update` is the only thing that changes one. Neither client has a
form for either and neither is getting one — a product is made and edited by
saying so in the app's chat, and the agent there reaches the same two requests
from a shell with `divan project create | update`.

**A card the board cannot place is not lost and does not become a product.** The
mirror below files the coding queue's tickets, and a ticket may name a folder no
product owns. It goes to the one hidden holding row every database is migrated
with: in no project list, in no project's count and on nobody's board, carried
on `divan.snapshot` as `unfiled` so that it can be seen, answered when waiting
on a person (counted in `needsYou` and `stuck`), and filed. It moves onto
a real board on the first poll after a product claims its path. Which product a
ticket belongs to is read off the **path** before the name — the ticket in
`~/projects/babysee/app` is babysee's because babysee owns that folder — and no
name on a product is ever written from a folder: a product called Atlas can be
checked out in `backend-v2`.

**Branches are the faces of a product**: `engineering`, `seo`, `analytics`,
`marketing`, `customers`, one row per project per branch, seeded when the
project is created. The set is open — `divan.project.create {branches}` adds
kinds beyond those five — because a product that grows a support desk should not
need a migration. Only engineering has a real source behind it today; the rest
report an empty `summary` and the client says so rather than drawing a number
nobody measured.

**Cards sit in one of five columns** — `ice_box`, `queued`, `in_progress`,
`review`, `done` — at an explicit `position` in it (`review` holds a ticket
while it is being verified; four-column product views fold it into
`in_progress`). There is no calendar and no due date: planning is the order of
`queued`, top to bottom, and it is an order somebody arranged by hand rather
than a sort. Positions are contiguous, and every request that moves a card
closes the gap behind it and opens one where it goes.

**The backlog holds a ticket.** A card whose ticket is not finished, moved into
`ice_box`, holds the ticket for as long as it stays there (`ustabasi hold`; a
running one is stopped, its branch and session kept). Moved to `queued` or
`in_progress`, the ticket goes on where it was. A held ticket is `held: true`
and `paused: true` with `status: "queued"` in `ustabasi.list`; `paused` is the
one the board files a card in the backlog by, since `held` also marks a blocked
ticket whose question Hermes still has. `ustabasi.list` also takes an optional
`closed_limit` (default 30) capping how many finished (`done` or `cancelled`)
tickets are returned alongside all open and failed ones, reports `closed_total`
on the reply, and carries `depends_status` on a ticket with `depends_on` (the
dependency's status before trimming, or `"missing"`).

**A card has two faces.** The human face is `title` — one line — and `summary`,
two or three sentences. The agent face is `goal`, `done_criteria`, `verify_cmd`,
`constraints`, `paths` and `notes`, as long as it needs to be. A card made out of
a ticket opens with the **first sentences of its brief** in `summary` — a
default, not a verdict: the box is editable and the first thing a person writes
replaces it. The rule was once that nothing of the agent's went on the human
face at all, and what that produced was an empty box on every card, because
every card on this computer is a ticket first. The board's card list carries the
human face and the marks only; `divan.card.get` is the one place both travel
together.

**Every card has an executor, or none yet.** `coding_agent` is ustabasi and is
the only one this daemon can start. `branch_agent` is the overnight
SEO/marketing/customer kind. `assistant` is a one-off piece of research or
writing. `human` is a card nothing runs on: it waits for a person and shows up
in `waiting`. `machine` says which computer the work runs on.

### The column is intent; the status is reality

This is the rule the rest is built around, and it is why they are two fields and
not one.

`column` is written by exactly one request, `divan.card.move`, and that request
is a finger on a screen. `agent_status` is written by the mirror, on the poll of
either request that draws work — `ustabasi.list` for the wall, `divan.snapshot`
for the boards — and is one of:

| `agent_status` | the queue said |
|---|---|
| `queued` | filed, waiting for a slot |
| `running` | a worker has it |
| `asking` | `blocked`, with a question — `agent_detail` is the question. This is what "waiting on you" is made of |
| `blocked` | `blocked`, with nothing said yet |
| `failed` | the verifier turned it down, or it gave up |
| `verified` | the verifier passed it. **Not** the same as the `done` column, which is somebody deciding they are finished with it |
| `cancelled` | it was called off |

A worker that starts, stalls, asks or fails at four in the morning changes
`agent_status` and nothing else. The card stays exactly where it was left, with
a mark on it. The one exception is the **import**, which happens once per
ticket: tickets that existed before the board become cards on their product's
engineering branch, and their first column is read off their status because they
have to land somewhere honest. After that the column is the person's.

The mirror also **creates nothing**. Not a project, not a branch, and not a
repository added to somebody's product because a ticket mentioned a folder inside
it: the whole of what it writes is cards and the marks on them. It used to make a
product out of whatever the folder was called, which is how the machine this was
written on came to have seventeen projects nobody had decided on and one called
"unfiled". The one card it moves is a card out of the holding place, onto the
board of a product that has since claimed its path — which is not a move on
anybody's board, because nobody had ever seen that card.

**A repository is a fenced path.** `repos` on a project and `repo` on a card are
checked against the daemon's allowed roots and denied paths exactly as a chat's
`cwd` is, on `divan.project.create`, `divan.card.create` and `divan.card.update`
— and once more inside `divan.card.move` before anything is filed. A card's
repository is the directory an autonomous worker is given a shell in, so it is
the last place on this daemon where an unchecked path from the wire would be
acceptable. Cards imported from the queue keep whatever repository the queue
recorded, which may be anywhere; they already have a ticket and are never filed
again, and the check on the way out covers them if anything ever tries.

The mirror is one way. The daemon reads the queue's database and writes what it
saw onto its own cards; the two writes in the other direction both go through
that queue's CLI — `ustabasi.note` to answer a question, and the filing that
`divan.card.move` does when a card is dragged into `in_progress` on the coding
executor. A card with no agent face is still filed: the summary stands in for the
goal and the title for the one done criterion the queue insists on, because a
board that demanded a specification before it would accept a drag would be a
form.

### Whether a product is alive at all

The board says what is being worked on and cannot say whether a product is
alive: an empty board with nine commits this week is a busy project, and four
cards nobody has touched since August is not. That fact lives in the
repositories the product owns, so `divan.snapshot` carries an `activity` map
beside the board — one entry per repository path any product on that machine
owns, each with `at` (the last commit's own time), `week` (commits in the last
seven days) and `today` (commits since midnight there).

The reading is cached for five minutes and the whole set runs against a time
budget: the phone allows a machine eight seconds for the entire answer, and a
computer with twenty products on it must not spend that on `git log`. A
repository there was no time to read is absent from the map and arrives on the
next poll — a card without a figure for a minute beats a request that times out.

Keyed by path, not by project, for the same reason the merge exists: isghocam's
site may be checked out on the studio and its API on the mini, and one product's
figure is the union of its repositories — while two machines holding the *same*
checkout must not have their commits counted twice. A path git would not answer
about is **absent from the map**, and the client then draws no figure rather than
a zero. What a product earns — the MRR, the DAU, the visits the frames put at the
top of a project card — has no source connected yet and is absent for the same
reason.

### What the code host says

The board and the git history above are both *here* — this computer's database
and this computer's checkouts. A pull request is neither, and the only thing on
the machine that can ask about one is the `gh` already signed in for whoever runs
the daemon. So `divan.snapshot` carries a `pulls` map beside `activity`, keyed by
the same repository paths, and it is the one reading on the answer that leaves
the machine.

Each entry is `at` (when it was read) and `open` — the open pull requests of that
repository, newest first, each with its `number`, `title`, `branch`, `draft`, and
its checks as a word: `failing`, `pending`, `passing`, or `null` where the pull
request has no checks at all. `failing` is the count of checks that are failing
and is zero otherwise. A word rather than the runs themselves, because a phone
draws `× 2 checks` and has no use for forty check names — and `null` is not
`passing`: a repository with no CI on it has not passed anything, and a green
tick nobody measured is the one figure a branch page must never show.

**An empty `open` is an answer and a missing entry is not.** The daemon asks only
about a checkout whose `origin` is a GitHub remote, read out of the local git
config, and only through a `gh` that is installed and answers; a repository that
is neither has no entry at all. A client has to be able to tell "nothing to
review" from "nobody could be asked".

The reading is cached for ten minutes — pull requests do not change minute to
minute and every miss is a request over the network — a refusal is cached exactly
as long as an answer, so a laptop with no network does not spend part of every
poll finding that out again, and the whole set runs against a budget of its own,
smaller than the git readings' because this one can hang on DNS rather than on
disk. A repository there was no time to ask about is absent and arrives on the
next poll.

### One view across several machines

Every Divan surface is every paired computer at once. A project is the context
and the machine is a detail of a running task: isghocam's site may be checked out
on the studio and its API on the mini, and that is one project with cards on two
machines, not two projects.

The daemon cannot do the merging. Each one knows only its own board, and the one
fact the merge turns on — how long ago each machine last answered — exists only
where the asking happens. So `divan.snapshot` is one honest answer per computer
and the client merges them (`app/src/divan.ts`), which is also what keeps a
sleeping laptop from taking the view down with it:

* **one snapshot per machine, per event.** On connect, when the app comes
  forward, and on a slow timer. Every request is timed out, and a machine that
  does not answer is one wait rather than a dozen.
* **the last answer is kept.** A machine that has gone quiet does not disappear
  from the view and its cards are not deleted: they are shown as they were, with
  how long ago that was, and the counters say they are incomplete rather than
  quietly dropping five running agents.
* **freshness is per machine.** Reachable or not, and how long since the last
  successful contact — carried on every project, card and agent that came from
  it, so a screen can mark the two rows that came from the silent machine and
  leave the rest live.
* **the active computer is not the scope.** Which machine the phone holds a
  socket to decides where a terminal opens and whose screen is mirrored, and
  nothing else. Switching it does not change what a board or a dashboard shows.

### The machine directory and its gateway

A panel served over HTTPS may only open secure sockets to its own origin, so it
cannot dial the plain `ws://` of another computer on the tailnet. The computer
that serves the panel therefore keeps a shared directory of the other Divan
computers and relays to them (`daemon/divan/fleet.py`).

* **registration is explicit.** `fleet.add {link}` takes the link a peer's own
  `divan pair` printed (or its QR JSON), connects with it before anything is
  written, and keeps the credential in `~/.divan/peers.json` (mode 600). Pairing
  the same address again replaces the credential and keeps the row's id. `divan
  peer add` (the link on stdin, or asked for at a terminal), `divan peer list`
  and `divan peer remove <id>` do the same from a shell. Being on the tailnet makes nothing a peer. A link-door code
  (`divan pair --link`) is taken as well: the peer is then reached through its
  door (`docs/LINK.md`), and its `host` and `port` are a loopback port of this
  daemon's; `addr` is the door's. `--replace <id>` keeps an existing row.
* **`fleet.list`** answers `{peers: [{id, name, host, port, addr, owner}], self}`
  — never a credential. `fleet.remove {id}` forgets a peer and asks it to revoke
  this computer's credential. Both changes are announced as `fleet.changed`
  with no payload; each client asks `fleet.list` again.
* **ownership.** A peer belongs to the person (`people` in config.toml) whose
  device registered it; other people's devices neither see nor reach it.
* **the gateway.** `/peer/<id>/ws` and `/peer/<id>/{upload,files,screen.jpg,
  dictate,dictate/warm,plane/pass}` and the named Office routes on the panel's own origin. The browser's token is
  checked exactly as on `/ws` — same doors, tunnel lock and Access sign-in; a bad
  one is a 4401. The peer is then reached with the gateway's credential, which
  the browser never sees. A peer that is unknown, someone else's, asleep or
  refusing the credential is declined before the handshake completes (HTTP: 404
  or 502), never with 4401, so the browser's token is not marked refused and the
  client simply retries. A peer that did not answer is not dialled again for
  2 s, then twice as long after each further miss, up to 120 s, and a socket
  asked for meanwhile is declined at once; one answer starts that over, and
  the log has one line when a peer stops answering and one when it is back
  (`fleet.Backoff`). When a browser leaves while the peer is still there, the
  peer's socket is kept for 30 s and that browser device's next socket to the
  same peer is relayed over it instead of a new dial (`fleet.Spares`) — not
  one with an answer still due, one a terminal or a sign-in was started on,
  or a one-shot (`?once=1`, which is passed on to the peer as one).
  `device.revoke_self` is refused on the relayed socket
  and `hello` loses its `device_name`, because the credential is shared.
  `account.export` and `account.import` are refused there as well, answered
  `forbidden` by the gateway itself and never forwarded: a sign-in is moved
  from the phone over the tailnet, not by whoever holds the gateway.
  `/peer/<id>/talk` relays a call (below, "The call") or a dictation
  ("Dictation"), whichever its `hello` asks for, under exactly the rule of
  `/peer/<id>/ws`: the browser's token as on `/ws`, and a peer that browser's
  person may reach; a browser that may not is closed (1008) before the peer is
  dialled. Its first frame must be a `hello`, or the socket is closed before
  anything the browser sent reaches the peer. A call acts on the computer no
  more than `/peer/<id>/ws` already lets the same browser act (a message to a
  chat, an answer to an approval), and asks its yes before the rest; the peer
  holds it under the gateway's credential, by its own rules for what a voice
  may do. Every browser behind one gateway is that one device to the peer, so
  the third call at once through the same gateway is refused (`4429`).

The peer Office frame uses `/peer/<id>/office/`. Its JS, WASM, font and
`/peer/<id>/office-steps.js` are public build assets served by the gateway.
Only `office/{stream,poll,chat,status,send,archive,report}` are forwarded;
these require the browser's gateway token and the same peer ownership check.
The gateway removes that token and authenticates upstream with the registered
peer's credential. Office sends carry a stable `client_id` across retries. A send refused with HTTP 409 includes `{code, detail}`; `delivery_failed` refuses the attempt; an already accepted identity stays permanently refused, while a pre-admission refusal has not reserved the identity. An explicit retry after this response uses a new id, while transport failures keep the same id.

`GET /plane/pass` includes `forward: true` when the configured Plane can be
served through this daemon's authenticated `/plane/forward/` mount. This is
an additive capability field; older direct clients can ignore it.
`GET /peer/<id>/plane/pass` returns `{base, upstream, forward, ticket, ticket_param}`.
The gateway issues a peer ticket only when the remote pass explicitly reports
`forward: true`. An absent or false capability (including a legacy peer or a
peer without Plane) returns `forward: false`, an empty `base`, and no ticket,
so clients retain the external-link fallback. Legacy direct passes without
this field remain usable at their own board origin.
`base` is the gateway's board origin, `upstream` is the selected peer's Plane
origin, and `ticket_param` is `divan_peer_pass` (direct board passes continue to
use `divan_pass`). The short-lived ticket binds the peer to the requesting
paired device. The board listener on the gateway's port + 1 exchanges it for
an HttpOnly pass and rechecks device pairing and peer ownership on requests.
The selected board is remembered at that board origin; each peer document also
pins its own signed `divan_peer_context` for navigation and subresources, and
`x-divan-board-pass` for fetch requests. Another tab opening a different peer
does not retarget that document's API calls or sockets. These fields are removed
before requests reach Plane. Opening the local board with its own ticket switches back. Peer Plane session cookies are kept apart
from the local board's and other peers' session cookies.

Plane uses root paths, so the peer board is served on the separate board origin,
not underneath `/peer/`. HTTP and WebSocket traffic reaches only the registered
peer's authenticated `/plane/forward/` mount on its daemon port, including for
link peers. That mount serves only the peer's configured Plane, with the peer's
normal session, framing and work-item rules. Both daemons need this route.
Through a public tunnel the gateway still needs a same-site `[plane] public`
address pointing to its board listener; a missing public address leaves `base`
empty and clients retain the external Plane link. No private Plane address
needs to be reachable from the browser when the board gateway is configured.

### The company board

The `board.*` requests are the same board as `divan.*` — the same tables, the
same `Board`, the same mirror — drawn as one company board that everybody who
shares the computer reads: every product, every item, the agent's included. They
have names of their own because a person's own daemon has a local `divan.*`
board of its own; the company's must be asked for by names a relay can forward
whole.

**Numbers.** Every product has a short `key` — 2 to 6 capitals or digits,
unique, read off its slug when it is made (`divan` is `DIV`, `grikoc` `GRI`; a
second product beginning with the same letters gets a digit, `DIV2`) — and every
card a number within its product, `seq`, said together as `ref`: `DIV-12`. The
migration numbered the cards that were already there oldest first; a new card
takes its product's next number, and a number is never given again, not even
after its card is deleted. A card moved out of the holding place onto a product
takes that product's next number.

**Marks.** `assignee` is a person's key, empty for nobody; the agent is not a
person, and its items say so with `executor` `coding_agent`. `priority` is
`urgent`, `high`, `medium`, `low` or `none`; cards the queue mirror imports are
`none`. `labels` is at most five short words. `created_by` is who wrote the card
down, empty for one the mirror made. `request_ref` is `person/id` of the
production request a card is, unique where set. `request_of` is the `person/id`
whose ticket the card was made for, on a card that is not the request's own:
the two say who may read it, and nothing else.

**Language.** A card is in whatever language its people write, and its ticket
is filed under the card's own title (`board.item.move` and `divan.card.move`
into `in_progress`): tickets are in the owner's language like the rest of the
board. The queue keeps that title out of git by itself (an ASCII branch slug, a
merge commit that names the worker's commit; `ustabasi/README.md`, *Languages*).
A card with no goal or done criteria of its own is filed with its summary and
its title in their place. The queue mirror never writes a ticket's title over
its card's.

**People.** A person is a stable key and a display name. On this daemon the
admin is the first name in `people` of config.toml (`owner` when there is none),
called what `owner_name` says, and every device paired with this daemon acts as
the admin. The people who share the Mac act as themselves, each through a socket
of their own (*The door*, below): `key` is their macOS user name, `name` the same
with a capital, and `admin` is false. The admin's key is never a person's: a user
of that name has no socket. Which socket a request arrived on is the
only thing that says who sent it; a name, a key or an `admin` inside a request is
not read. An item can be given to a name in `people` or to the admin, exactly
as the key is written; any other key is `no_person`, so nobody can make one up
that reads like the admin's. Whoever has an item already may keep it.

**Rights.** One rule, asked by every `board.*` request before it reads or
writes anything, and refused by the daemon with `not_allowed` — never only a
button a client hides:

| who | may |
|---|---|
| everyone | read every item and comment under it, except a production request and the ticket filed for it, which only the admin and the person who sent it read, and the queue's other tickets in the holding place, which only the admin reads |
| everyone | create items, for a person or for the agent; an item created by anybody but the admin lands in `ice_box` |
| a person who is not the admin | move and edit a person's item (not the agent's, not a request) that is assigned to them, or that they created and nobody has yet; handed to the agent, it goes to `ice_box`, and only the admin moves it from there |
| the admin | move and edit anything, answer the agent (`board.answer`), decide requests (`board.request.decide`), plan sprints (`board.sprint.*`) |
| a meeting's writer and the people at it | change it (`board.meeting.update`, `board.meeting.entry`, `board.meeting.card`, `board.meeting.delete`), as the admin may |

**How fast.** One person, the admin included, may send 60 writes a minute
(`board.item.create`, `board.item.update`, `board.item.move`, `board.comment`,
`board.answer`, `board.request.decide` together); the next is `rate_limited` and
nothing is written. Reads are not counted. Through the door (below) it is 30
writes and 120 reads a minute.

**History.** Comments and the board's own events are kept in an append-only
table, one row per event, never a list read and written back: `created`,
`moved`, `assignee`, `priority`, `labels`, `comment`, `answer`, `request`, `kind`, `sprint`, `epic`, `parent`. Each
stores its kind and its values; the clients put them into words, in their own
language. An item keeps its newest 50 comments and its newest 50 `request`
events. `board.item.get` adds the agent's steps, read off the queue.

**Production requests.** A person's request to put their prototype in
production (`divan-request send`, [MULTIUSER.md](MULTIUSER.md)) is one card. The
daemon reads the requests only through `ops/people/divan-people requests list
--json` from its own checkout, on board reads and at most every 15 seconds, and
keeps exactly one card per request, `request_ref` `person/id`: on the product
that owns `<requests.projects>/<repo>` (the site pack's folder of the admin's
clones), else in the holding place until one does. `new` and `approved` sit in
`ice_box` with `waiting_approval`; `rejected` goes to `done` with `cancelled`;
`queued` puts the approval's ticket on that very card — the mirror follows the
card from then on and never makes a second one, and a card the mirror had made
for the ticket first is folded into it, with what was said under it. Which ticket
that is comes off the queue: one that starts from exactly the request's own
branch, `<requests.branch_prefix><person>-<id>`, and is not on another request's
card; the number in the request's status only chooses between several. Every
read tries again while the card has not got it, so an approval that was cut off
or a queue that could not be read is made good by a later read. Until then, and
from the first read that sees it, the ticket's own card is the admin's and the
sender's alone: its goal is the sender's words. A `request` event is written
when the state or the note changed, and only then; the note is at most 600
characters, more is cut. The card moves when the state changes or its ticket
arrives and is left where a person put it in between, as a ticket's card is. No
site pack, no spool or a tool that fails means no request cards and one line in
the log, and never a failed board read.

**The door.** On a shared Mac every person has a daemon of their own and the board
is on the admin's, which they cannot reach over the network
([MULTIUSER.md](MULTIUSER.md#the-company-board)). `host.status` says where a
daemon's `board.*` is answered from, in `board`: `home`, its own board, or
`relay`, the company's. A `relay` (`board_home` in its config.toml) forwards
**every** `board.*` request it is sent through that person's Unix socket on the
admin's daemon, and answers with what came back: the same data and the same error
codes as at home. So a client asks the daemon it is paired with and needs to know
nothing else. In `board.snapshot`, `home` is then the admin's computer and `you`
the person.

A relay also keeps **the company's products** as its own: every 30 seconds it asks
`board.snapshot` with the `rev` it last had, and writes each product it lists
(not the holding place) into its own products with the same `id`, `slug`, `key`,
`name`, `stage` and `started_at`, marked `company: true` in `divan.projects` and `divan.snapshot`. Their
folders are the person's own clones: a git folder right inside one of the daemon's
allowed roots whose `origin` ends in one of the product's `repos` names (a mirror's
`/opt/repos/<name>.git`, or the code host's). So the home page lists them and a
chat at work in such a clone is filed under its product, a chat filed before the
clone was there included. On the relay they are read-only: `divan.project.update`
of one is `company_project`, and creating a product with one's slug is
`bad_project`. A product the admin no longer lists is archived there, not
deleted, and is no clone's folder any more: no list names it, no new chat is
filed under it, and the chats that were keep its id and lose its name until the
admin lists it again, when it is all as it was. One whose slug a product of the
person's own already has is left out, and one whose key it has comes without a
key. While the socket does not answer, the products stay as they were last seen.

**Admins only.** A product the admin set `admins_only` (`divan.project.update`)
is, to anybody who is not an admin (not in `board_admins`), a product that does not
exist. `board.snapshot` leaves it out together with everything under it (its items,
sprints, meetings and open items), so a relay stops listing it with the next look
(above). Every other request that names it, or an item or meeting of it, is
answered exactly as for an id nobody has (`no_such_project`, `no_such_item`,
`no_such_meeting`), before the rights rule is asked: it cannot be told from a
product that was never made. Admins, the admin's own devices included, are told
nothing different, and turning it off gives the product back. A production request
for one of its repositories is a card in it, so its sender no longer sees it on
the board; `divan-istek status` still does.

On the socket it is HTTP: `POST /rpc` with `{type, data}`, at most 64 KB, answered
with status 200 and `{type: "ok", data}` or `{type: "error", data: {message, code}}`,
as on the WebSocket. `board.snapshot`, `board.item.get`, `board.item.create`,
`board.item.update`, `board.item.move`, `board.comment`, `board.item.plan`, the
`board.sprint.*` and `board.meeting.*` requests, `board.people` and the
`board.minutes.*` requests are answered there (the sprints still only for the
admins the door names). Any
other type, `board.answer` and `board.request.decide` included, and any other
method or path, is `not_allowed` before the board is asked, and the rights rule
refuses the admin's two on its own as well. A person makes at most 30 changes a
minute (`rate_limited`); reading is not counted.

A relay gives up after 8 seconds with `board_unreachable`, and tries afresh on the
next request: a client keeps polling and the board is back with the first poll
after the admin's daemon is. A change that ended in `board_unreachable` may still
have been made when the time ran out on it, so read the board before sending it
again.

| code | when |
|---|---|
| `board_unreachable` | from a relay: the person's socket is not there, refuses the connection, or did not answer within 8 seconds |
| `board_untrusted` | from a relay: there is a socket, and it or its folder belongs to somebody who is not an administrator of this computer or can be written by anybody; nothing was sent |
| `too_large` | through the door: the request is over 64 KB |
| `bad_request` | through the door: the body is not `{type, data}` |
| `not_allowed` | the rights rule above says no, or the door does not answer that type |
| `not_asking` | `board.answer` on an item whose ticket is not asking |
| `no_such_item` | no item has that `item_id` |
| `no_such_sprint` | no sprint has that `sprint_id` |
| `bad_sprint` | a sprint's dates or state do not allow it: it ends before it starts, another is active, it is not the active one |
| `no_such_meeting` | no meeting has that `meeting_id` |
| `bad_meeting` | a meeting with no title, a sprint of another product, an empty point or decision, a decision that is a card already |
| `no_person` | the assignee's `key` is neither a name in `people` nor the admin's |
| `rate_limited` | the caller has sent 60 writes to the board in the last minute, or, through the door, 30 writes or 120 reads; nothing was written or read, try again shortly |
| `request_refused` | `divan-people requests` said no to a decision; the message is its own words |

## Resident agents

An agent with a home chat, routines that wake it on their own, and a presence
([RESIDENTS.md](RESIDENTS.md)). An agent becomes a resident the first time a
routine is made for it or its home is asked for; the chat a routine is made
from becomes its home when it has none, and is pinned. `agent_id` is the id
`agent.list` gives (`user:hermes`); a chat with no agent is a resident of its
own, `chat:<chat id>`. A routine runs in the folder of the chat it was made
from. Every request that makes or changes routines may carry `from_chat`, the
chat the asking command runs in (`divan routine` sends `DIVAN_CHAT_ID`), and is
refused with `background_chat` when that, or `chat_id`, is a routine's own run.

| type | data | returns |
|---|---|---|
| `resident.list` | – | `{residents: [{agent_id, home_chat_id, provider, account_id, proactivity, quiet_hours, paused, model, effort, settling, routines, label, description, character, color, glyph, last, presence}]}` — `routines` counts the enabled ones; `quiet_hours` is `"22:00-08:00"` or null. `settling` is true while the agent is deciding on its own routines. `character` is the id of the look the agent is drawn as, one of `agent.looks`. `last` is the home chat's last line. Two residents that would look alike (an older database, an agent made elsewhere) are told apart on the way out: the newer one is given the first free character. A computer whose roster is empty starts it with Hermes, when Hermes is installed, with no home until it is opened |
| `agent.create` | `{name, label?, description?, character?, color?, prompt?, proactivity?, quiet_hours?, provider?, account_id?, cwd?}` | `{resident, chat_id}` — an agent made on the panel: its definition is written into the panel's own agents folder (`<DIVAN_HOME>/panel-agents`), which every sign-in reads after its own, so the agent outlives a change of account; a name any agents folder on the computer already has is refused, it becomes a resident and its home chat is opened. `prompt` is its character in the person's words. The agent settles in by itself from there (below). `bad_agent` (no name, a character `agent.looks` does not list), `agent_exists`, `character_taken` (no two agents look alike: a character another resident has is refused, and with none named the first free one is given) |
| `agent.looks` | – | `{version, looks: [{id, label, posed, head, poses}]}` — every look an agent can be drawn as: the daemon's defaults with this computer's own pack over them ([AGENT-ART.md](AGENT-ART.md)), in the order a new agent is given one. `poses` maps a pose to a file name: `face` always, and for a `posed` look `front` (thinking), `back` (a routine running) and `walk-front` (news) where it has them; a client draws `face` for a pose a look lacks. `head` is the file for a face in a list. `version` changes whenever the pack does: a client keeps the pictures by it, and asks for the list again with the roster |
| `resident.home` | `{agent_id \| chat_id, account_id?, provider?}` | `{resident, chat_id}` — the agent's home chat, opened (and the agent made a resident) the first time |
| `resident.notice` | `{agent_id, title, text, key?}` | `{chat_id, seq, posted}` — words this computer has for the owner (a new production request, from `divan-people requests notify`), said by the agent in its home chat as a message of its own, without a turn: delivered the way a routine's report is (below), with `origin` `{kind: "notice", title, key?}` and a `segment` of 2000000 or more. Answered once it is written; a turn running in the home chat is waited for up to a minute first. The same `key` again in that chat posts nothing and answers `posted: false` with the first one's `seq`, so a caller that lost the answer asks again safely. `text` is 1-20000 characters, `title` one line of at most 120; no control characters but line breaks and tabs, and no format characters (`bad_notice`). Refused from a routine's own run chat (`background_chat`) |
| `resident.set` | `{agent_id \| chat_id, proactivity?, quiet_hours?, paused?, model?, effort?}` | `{resident}` — `proactivity` is `off`, `low`, `normal` or `high`: `off` stops checks and leaves tasks, the others set how high the bar for reporting is. `quiet_hours: "off"` or null clears them. `paused` stops every routine. `model` and `effort` are what a routine with no model of its own runs on (and the home chat opens with), checked against the catalog `chat.create` uses for the resident's tool; `""` clears either, back to the tool's default. A new model that lacks the stored effort clears the effort. `bad_proactivity`, `bad_quiet_hours`, `unknown_model`, `unknown_effort` |
| `agent.remove_resident` | `{agent_id}` | `{removed}` — an agent off the roster with its routines; a panel-made agent's definition is deleted too. Its home chat stays as an ordinary chat, unpinned |
| `agent.get` | `{agent_id}` | `{agent_id, label, description, character, color, persona, editable}` — what an agent's sheet edits. `persona` is the personality as the person wrote it; `editable` is false for an agent not made on this panel (installed, shared, or a person's own file), which is shown and not changed |
| `agent.update` | `{agent_id, label?, description?, character?, color?, persona?}` | `{resident}` — change an agent made here; only what is sent changes. For an agent not made here (Hermes from the store) only `label` and `character` are taken, and kept on the roster rather than in its file. Its home chat takes the new definition on its next turn. `agent_not_yours`, `no_agent`, `bad_agent` |
| `routine.list` | `{agent_id? \| chat_id?, limit?}` | `{routines, runs}` — one agent's, or every routine on the computer; `runs` newest first, each with its routine's `title` |
| `routine.add` | `{agent_id \| chat_id, title, prompt, schedule, kind?, model?, gate?, max_minutes?}` | the routine: `{id, agent_id, title, prompt, schedule, kind, model, cwd, gate, max_minutes, enabled, next_run_at, last_run_at, last_status, fail_streak, created_by, created_at}`. `schedule` is `every 30m`, `daily 08:00`, `weekdays 09:00`, `mon,thu 09:30`, `at 2026-12-01 09:00` or a five-field cron line, in the computer's local time. `kind` is `check` (default: may stay silent, held by quiet hours, proactivity and the daily cap) or `task` (always reports, runs regardless). `gate` is an optional shell command run before a scheduled run starts the model: empty or unchanged stdout ends the run `quiet` (`note: "gated"`) without opening a chat, different stdout is appended to the run prompt, and a non-zero exit or timeout still starts the model with the error appended. Whether stdout changed is judged on all of it; the first 8 KB are what the prompt is shown, with secrets blanked. A gate runs with nobody there to approve it, so one the command guard would refuse or put to the phone in a chat (printing a keychain value, destroying data, sending a secret off the machine) is refused (`gate_refused`), and a stored one like it fails its run without running. `max_minutes` is how long one run may take before it is stopped and counted as failed: a whole number up to 720, and 45 minutes when it is null. Runs with a limit above 45 minutes hold all but one of the places at most: another such routine stays due until one of them is over, and is skipped as too late when that outlasts its grace. `created_by` is `agent` when it came through `divan routine` from a chat, `self` when the agent set it while settling in, where only recurring checks at least an hour apart are taken, and at most four (`settling`, `too_often`, `too_many_routines`). Refused from a routine's own run chat (`background_chat`). `bad_schedule`, `too_often` (under five minutes apart), `too_many_routines` (twenty enabled per agent), `gate_refused`, `bad_routine`. A one-off (`at …`) whose run fails is tried again 10 minutes later and then an hour after that; the owner hears of the first failure, with when it is tried again, and of giving up |
| `routine.update` | `{id, title?, prompt?, schedule?, kind?, model?, gate?, max_minutes?, enabled?}` | the routine. `gate: ""` or null clears the gate. `max_minutes: 0` or null goes back to the default. `enabled: false` pauses it; `true` resumes it from its next occurrence and clears its failure streak. `no_routine`, `gate_refused` |
| `routine.remove` | `{id}` | `{removed}` — its runs stay on record |
| `routine.run` | `{id}` | `{run_id}` — once, now, beside the schedule, skipping any gate. `routine_running` when a run of it is still going, `busy` when no place is free for it |
| `routine.runs` | `{routine_id? \| agent_id?, limit?}` | `{runs}` — `{id, routine_id, agent_id, slot, started_at, ended_at, status, chat_id, note, delivered, title, created_by}`; `status` is `running`, `quiet` (said `[SILENT]`, or nothing, as a check, or `note: "gated"` when the gate found nothing new), `reported`, `failed` or `skipped` (too late to run, the last run still going, or a one-shot held by quiet hours, proactivity or a pause; `note` says which). `delivered` is whether it reached the home chat: a report past the daily cap is kept and not sent |

An agent settles in once, as soon as it has a home: one run, like a routine's,
in which it decides what to keep an eye on and sets those routines itself.
Nothing of it is delivered to the home chat, but that it gave up after ten. `routine.add` is taken from that run's chat, for that agent
only; nothing else that changes routines is. Not a chat with no agent, and not
an agent that is paused or whose proactivity is `off` (it settles in when that
changes). A failed run comes back after half an hour, then two, eight, and
daily. It is in no list of routines; its runs are, titled "Settling in".
`resident.list` says `settling` while one is going.

In its home chat the agent is also told what the home is: talk briefly,
hand work longer than a minute to a background agent and keep talking, set a
routine rather than promise, and ask before anything outbound.

A run is a background chat (`background: 1`, archived, so the lists put it with
the jobs) on the agent's account and model, in the routine's folder. Its turns
do not bring it back to the list or send a push; an approval it stops on does. What it reports arrives in
the home chat as a durable `message.assistant` whose `segment` is 1000000 plus
the run id, so it never joins a bubble a turn is writing, and whose `origin` is
`{kind: "routine", routine_id, run_id, title, status, chat_id}` — `status`
`reported` or `failed`, `chat_id` the run's own chat. The home chat's
`done_at` moves (the list's "not seen" light; a report waits up to ten minutes
for a turn running there to end first) and a push goes out with
`kind: "done"` and the chat's id, no words of the report in it. The next
message to the home chat is sent to the agent with what was delivered since
its last turn in front of it; a notice (`resident.notice`) is in that list
too, marked as this computer's words rather than the agent's.

Events:

| event | data |
|---|---|
| `routines.changed` | `{agent_id}` — a routine was added, changed or removed, or a run started or ended: ask `routine.list` again |
| `agent.presence` | `{agent_id, state, detail, since, home_chat_id, step?}` — `step` is the step its chat is on, in words ("Reading server.py"), while it thinks or a run works; sent when the state moves; `chat_id` on the envelope is the home chat. `state`, worst news first: `paused`, `needs_you` (a run or the home chat waits on an approval), `thinking` (the home chat is in a turn), `working` (a run is going, or the home chat left background work; `detail` names it), `failed` (a run failed since the home chat was last seen), `news` (something was delivered and not yet seen), `resting` (quiet hours), `idle` |

## Terminal

`term.*` is a shell on the computer, driven from the phone or the panel
(`daemon/divan/term.py`). It is behind a switch: `terminal` in config.toml.
A new install writes `terminal = false`; a config.toml from before the key
existed reads as `true`, so a computer already using its terminal keeps it.
With it off, every `term.*` answers the error code `terminal_disabled`, no pty
or process is started, shells still open are ended, and `host.status` carries
`terminal: false`. Nothing on the wire turns it on: only an edit of
config.toml, which is re-read without a restart (like `ask_for`), written back
by every save, and logged as a WARNING whenever the value changes.

With it on, it is exactly as reachable as `chat.*` and no more: a
socket `/ws` admitted, by the same doors, lock and sign-in — an unpaired,
revoked or wrong token is closed with 4401 before it can ask. A tunnel
browser's token opens it too. A terminal belongs
to the person (`people`) whose device opened it; another person's devices
neither list nor drive it (`no_term`). Output goes to the attached sockets, not
to every client, and is never written to the database.

Nothing is left running: the last `term.close` ends the shell; a shell no socket
has been attached to for five minutes, or that has neither read nor printed
anything for thirty, is ended by a reaper; and a daemon that stops ends them all.
Each `term.exit` follows the shell being reaped, so there is no zombie behind
it. POSIX only for now: on Windows `term.open` answers `term_unsupported`.

Through the gateway (`/peer/<id>/ws`, below) `term.*` is relayed untouched, so a
panel opens a shell on whichever computer the socket is for. The peer sees the
gateway's credential, so on the peer that shell belongs to the person the
gateway's device is listed under.

## Push notifications

A chat's banner is its title over the start of its reply (180 characters at
most), and an approval's says what is asked (`Approval pending: …`); known
secret values are blanked out of both. The `data` of a notification says
what it is *about*, and the phone routes on that:

| key | what a tap opens |
|---|---|
| `chat_id` (with `kind` `approval` or `done`) | that chat |
| `kind` `handover`, with `chat_id`, `handover_id` and `reason` | that chat, scrolled to the handover's card (see *Handovers*) |
| `kind` `captcha`, with `captcha_id` and `reason` (no `chat_id`) | the full-screen handover view, titled and masked for its `reason`: a check the computer's own sign-in hit |
| `ticket_id`, or `ticket` | that ustabasi ticket |
| `device_id` | which pairing it was sent to — a phone paired to two computers switches to the one that actually has the chat rather than opening it against whichever one it happens to be connected to |
| `kind` `tunnel_new_address` or `tunnel_locked` | nothing — it is about the tunnel's door, not a chat, and the body says which device or which address (`docs/TUNNEL.md`) |
| `kind` `signin_days`, `signin_day` or `signin_none` | nothing — a sign-in ends within 3 days, within a day, or no Claude account is signed in at all; the body names the account by its label |
| `kind` `update_held` | nothing — an update of this computer has been waiting for 6 hours or more; the body says what holds it |

This daemon sends the `chat_id` ones, the tunnel's two, the sign-in's three and the update's one. A ticket push comes from the
ticket queue itself, which is a separate program: it builds the notification out
of the ticket's number, its title and what happened, never out of the message —
an escalation quotes the worker and the worker quotes the repository, and none
of that belongs in a banner that travels through Expo's servers. It names the
ticket `ticket`; the phone takes `ticket_id` as well, because the key is an
agreement rather than one program's spelling of it.

A tap that launches the app cold is held until the keychain is open and Face ID
has been answered, then delivered — so it lands on the chat or the ticket rather
than on the list.

## Events

| event | durable | data |
|---|---|---|
| `host.status` | – | host information (on connect). Among it `terminal`: whether this computer answers `term.*` at all (`terminal` in its config.toml, see *Terminal*); absent on a daemon from before the switch, which always did. And `board`: where `board.*` is answered from, `home` (this daemon's own board) or `relay` (the company's, on the admin's daemon of a shared Mac; see *The company board*); absent on a daemon from before it, which never forwards. And `power`: `{ac, percent}` from `pmset -g batt` on a Mac (`percent` null with no battery), null elsewhere |
| `chat.created` / `chat.updated` / `chat.deleted` | – | chat |
| `groups.changed` / `chats.changed` | – | `{groups}` / `{chats}` — the full list, when another device changes a group |
| `message.user` | ✓ | `{text, attachments, delivery_state?, queued?, from_chat?, from_name?, notice?, quiet?}` — `delivery_state` is the current per-message ledger state; `queued` is its compatibility projection. `notice: true` marks a note the daemon itself wrote into the chat (the ticket queue's), `quiet: true` one the daemon or a script wrote into a chat kept out of sight: neither is the person's words |
| `message.transcribed` | ✓ | `{seq, text, attachments}` replaces the text and attachments of the existing user message at `data.seq`. Its own event sequence lets a reconnect catch up. The original history row also carries the result. |
| `message.delivery` | ✓ | `{deliveries: [{seq, state}]}` — updates only the user rows with these event sequence numbers, including messages without a client ID |
| `turn.started` | – | – |
| `text.delta` | – | `{segment, text, reset?}` — the same `segment` appends to the same bubble; when `reset` is true, any open streaming bubble for `segment` is cleared first (and replaced with `text` when non-empty), so an aborted attempt that the provider retries leaves no partial fragment on screen |
| `thinking.delta` | – | `{text}` |
| `message.assistant` | ✓ | `{segment, text, attachments?}` — the segment's final form; replace the live text with this. `attachments` lists the files the text names by local path (see below) |
| `tool.use` | ✓ | `{id, tool, input}` — every string in `input` is masked for key-shaped values, as a tool's output is. A `tool` named `mcp__divan-widgets__<name>` is a card (see *Widgets* below): `input` is the card's content, uncut, on Codex too. Gemini chats are not given the cards: its protocol shows a tool's title, never its arguments. On Gemini `input` is what the title says (`command` for a shell, `file_path` for a file tool) |
| `tool.result` | ✓ | `{id, output, is_error}` |
| `approval.request` | ✓ | `{request_id, tool, input, structured?, preview, danger, reason, hazard?}`. `structured: true` marks a provider-initiated user-input or elicitation form rather than a tool execution request. `hazard` is on a shell command's request: what the command guard found in the folder the shell stood in, before the machine's `ask_for` was applied (null: nothing). `reason` and `danger` say what a person is asked about; `hazard` is what a voice on a call must not approve |
| `approval.resolved` | ✓ | `{request_id, decision, why?, note?}` — `decision: "expired"` carries `why` (`timeout`, or `restart` when a daemon restart dropped it) and a plain-words `note` |
| `turn.done` | ✓ | `{cost_usd, cost_total_usd, session_id, usage, duration_ms, num_turns, stop_reason}` — `cost_usd` is what this turn spent; `cost_total_usd` is the CLI's running total in `session_id`, which a resumed session carries on |
| `turn.error` | ✓ | `{message, code?, cost_usd?, cost_total_usd?, session_id?}` — the cost fields when the failed turn reported a running total; `code: "daemon_stopped"` is written on the way *back up*, for a turn that was running when the process ended. Nothing else could write it: `text.delta` is not durable and the answer only lands as `message.assistant` once it is whole, so without this line an interrupted turn is a question with silence after it and a chat that reads as idle |
| `limits` | – | `{account_id, provider, window, status, utilization, resets_at, overage_status, overage_resets_at, overage_disabled_reason, is_using_overage, windows: [...], windows_complete}` — what is left of the plan. Claude sends it while a turn is running; Gemini sends its `five_hour` window as `rejected` when a turn is refused for its quota, held for an hour until `agy usage` (asked every three minutes while a device is connected) gives the real figures and reset times. Codex sends it when a turn is refused for its usage limit: the windows its last rate-limit report had at their end as `rejected`, each with its own `resets_at`, or, where it reported none, its `five_hour` window held until the error's reset time or for an hour. A stored row that came with `is_using_overage` also carries `using_overage_until`, when that report stops speaking for the plan: the first of its windows to roll over. Only while a turn is running, and the account it describes is the provider's fixed `account_id`, even if the chat settings changed during the turn. Older daemons omit that identity; clients then fall back to the chat row. `windows` is every window; the fields beside it describe only the one the tool singled out. **`windows_complete` says whether `windows` is the whole plan.** It matters because a one-window list cannot be told from a complete list of one: where it is true, a window missing from the list is a window the plan no longer has and the stored copy must be dropped — an overage allowance that was spent stops being reported at all, and a client that merges instead of replacing draws a full ring from it for days. Where it is false or absent, the report adds to what is known and says nothing about what it omits |
| `limits.changed` | – | `{accounts: {<account_id>: [window, …]}}` — every plan as `limits.get` gives it, sent when the daemon's own poll of the service (every three minutes while a device is connected) found one that moved. Replaces the client's copy |
| `account.switched` | ✓ | `{from, to, reason, provider}` — the pool moved this chat to another sign-in; `provider` is the tool it is on now, which may be another tool (see *The account pool*) |
| `pool.exhausted` | ✓ | `{account_id, window, until}` — the plan is spent and there was nowhere to move to |
| `handover.open` | ✓ | `{handover_id, reason, url, title, deadline}` — an agent of this chat ran `divan handover` and waits on a person (see *Handovers*). `reason` is `captcha`, `login` or `code`; `url` is the tab's address without its query or fragment |
| `handover.closed` | ✓ | `{handover_id, reason, state}` — it is over. `state` is `done`, `cancelled`, `timeout`, or `dropped` when the daemon stopped while it was open (written by the next start, once) |
| `hermes.review` | ✓ | `{scopes, actions}` — Hermes Agent's review after a turn ran (`docs/hermes.md`). `scopes` is what it reviewed (`memory`, `skills`); `actions` is what it changed, in Hermes's own words, empty when it changed nothing or could not run |
| `pool.updated` | – | `{settings, accounts}` — someone changed the pool from another device |
| `update.available` | – | the whole of `update.status` — the daemon holds the fetch loop and says so when it finds this computer behind, or its panel stale |
| `daemon.restarting` | – | `{state, reason, pending, deadline, forced}` — `state` is `draining` (waiting, and `pending` says for what; re-sent whenever that count moves), `stopping` (the sockets are about to close; reconnect rather than treating it as a dropped connection) or `cancelled` (it is not happening; sends are accepted again) |
| `update.applied` | – | `{revision, web, release, last_update, error}` — an update landed, this one's or somebody else's. `error` is set when the daemon updated but the panel did not rebuild |
| `term.output` | – | `{term_id, data}` — what the shell printed, as text (UTF-8, bytes that are not are replaced), to the sockets attached to it only. Coalesced every 10 ms, at most 64 KB an event |
| `term.exit` | – | `{term_id, code}` — the shell ended: `exit`, `term.close`, or the reaper. `code` is its exit status, negative for a signal |
| `phone.paired` | – | `{device_id, name}` — a device paired through the link door just now (`pair.phone`, `divan pair --link`), so that a screen showing a pairing code can say it worked |

Older daemons send only the arrival-time `queued`/`held` flags. Clients keep
those messages queued through the preceding turn, consume them in FIFO order
on the next observed `turn.started`, and reconcile completed turns from
`turn.done`/`turn.error`. A later answer after that boundary can establish that
the next message started when a live start event was missed. This fallback does
not override explicit delivery states. Old history cannot prove a pending
message's current state until a later turn boundary is available. The phone
may cache `_clientTurnStarted` in the preceding event's data as local evidence;
it is never sent as a request or assigned a synthetic durable sequence.

Chat `status`: `idle | running | awaiting_approval`.

Delivery states are `pending | held | running | done | cancelled | failed | unknown`.
Only explicit `pending` and `held` can mean queued. A newly admitted idle send
sets `queued: false` on its live user event while dispatch is being published;
clients suppress the badge for that brief admission boundary. The original arrival boolean is
not evidence of a current queue: new clients connected to older daemons omit
that badge when the state is unavailable. Older clients ignore delivery events;
their next history load receives a corrected `queued` projection. Completion
and error events also carry optional `deliveries: [{seq, state}]` for their own
turn, never the next queued message. Dispatch, cancellation and preparation
failure persist targeted delivery events, so reconnect catch-up can update a
previously loaded bubble. All history reads project the current ledger state
onto user rows and delivery updates, including older pages and migrated rows;
replaying history cannot restore a past pending state. No message is resent or
modified to repair presentation.

What the chat lists light a row with, on the chat (not per device), none of it moving `updated_at`:
`done_at` — when a turn last ended; `done_failed` — `1` if it ended in an error;
`seen_at` — when somebody last looked (`chat.seen`); `bg` — what the chat left running
in the background after its turn ended, `[{id, kind, label, since}]` with `kind` the
CLI's task type (`local_agent`, `local_bash`, `local_workflow`, …). `bg` is emptied when
the CLI closes and when the daemon starts. A row is lit, worst news first: awaiting
approval, running, background work, then `done_at > seen_at` (green, or red when
`done_failed`). An idle session with background work under three hours old is not reaped.
Alongside `task` and `done`, `done_times` records the timestamp (in seconds) when
each line of `done` first appeared, kept across recaps so a product's Today section
lists only lines completed since midnight.

## Passwords

The person's passwords live in a Vaultwarden account the daemon signs in to
(`daemon/divan/vault.py`, `[vault]` in config.toml). The daemon decrypts; a
client never sees a key, and sees a password only on `vault.reveal`.

| type | data | answer |
|---|---|---|
| `vault.list` | `{}` | `{items: [{id, name, username, uri, has_password, has_notes, shared, collections, edit, view_password, revised}], collections: [{id, name, org, read_only}], unreadable}`. No password and no notes in it. `shared` is an item in an organization's collection, seen by every member given it; `edit` false is one this account may only read; `view_password` false is one whose password its collection hides. `unreadable` counts items that did not decrypt and are left out |
| `vault.reveal` | `{id}` | `{password, notes}`, on this socket only: never an event, never logged, not masked. From then on the daemon masks that password wherever else it turns up |
| `vault.save` | `{id?, name?, username?, password?, uri?, notes?, collection_id?}` | `{id}`. Without `id`, a new item (`name` required), into `collection_id` to share it, else the account's own. With `id`, a field left out stays as it was, and a replaced password goes into the item's history. An item does not move between the account's own vault and a collection |
| `vault.delete` | `{id}` | `{}`; the item goes to the server's trash |
| `vault.code` | `{lang?}` | `{to, resend_in}`: a six-digit code was mailed to `to`, shown in part, worded in `lang`. Asked again within `resend_in` seconds, no second mail goes out; ten mails an hour |
| `vault.unlock` | `{code}` | `{unlock, seconds}`. The four requests above carry `unlock` for the next `seconds` (600). A code works once, for ten minutes, and dies at the fifth wrong one |

The last two exist for a computer whose `[vault]` has `code_to`
(`daemon/divan/vault_lock.py`, where the settings are). There the four requests
answer `vault_locked` to a device without a live `unlock`. The phone app is not
asked: it asks the phone's own lock before it shows the screen, unless the phone
has none or the app is older than that. A device that a browser has ever greeted
from is never taken for a phone, so a phone paired with the link a browser used
too is refused until it is paired with one of its own. Nor is this computer's command line asked, which
is how an agent runs `divan vault`. So the code guards the panel's Passwords page,
not the vault from somebody who can already talk to an agent or a terminal here,
or pair a phone.

Errors carry a `code`: `vault_not_set_up` (no `[vault]` here), `vault_unreachable`,
`vault_auth`, `vault_no_password` (the master password is not in the keychain),
`vault_kdf` (an Argon2 account, or PBKDF2 rounds out of range), `vault_missing`,
`vault_read_only`, `vault_hidden`, `vault_invalid`, `vault_refused`, `vault_crypto`,
`vault_locked`, `vault_code_wrong`, `vault_code_expired`, `vault_code_wait` (the
hour's mails are spent, or five wrong codes were typed within the last minute), `vault_code_mail` (it could not be mailed).
A refused sign-in is not tried again for a minute.

## Handovers

An agent whose browser needs a person runs `divan handover` and blocks:

    divan handover --reason captcha|login|code [--url-match S] [--port N]
                   [--selector CSS] [--until url:SUBSTR|selector:CSS|gone] [--timeout S]

`captcha` is the captcha box alone; `login` is a site's sign-in page, where the
person types their own password; `code` is a page asking for a one-time code
(an authenticator app's, an e-mail's). A login or a code is the whole visible
page, never closed in on a field: the person taps or Tabs to the next one as on
a page of their own. It is over
when `--until` holds (the address contains `SUBSTR`, an element matches `CSS`,
or for `gone` the box goes); without it a captcha ends when its box goes or the
page holds its token, and a login or a code when the page leaves the address it
was opened at. A `url:` match the opening address already has
(`/login?next=/home` for `url:/home`) does not count: then only another page
with `SUBSTR` in its own path, not its query, ends it. The command prints `outcome: done`, `cancelled` or `timeout` and
exits 0 only for `done`. What the person typed goes to the page and nowhere
else: not into an answer, an event, the daemon's log or the command's output.
`divan captcha` is the older name of `--reason captcha` and keeps its `--url`
and `--whole`.

Everything goes through the browser's DevTools port (`captcha.py`):
screenshots with a clip, `Input.dispatchMouseEvent`, `Input.insertText` and
`Input.dispatchKeyEvent`. `Runtime.enable` is never sent, and a touch lands
only inside the region the phone was shown.

| request | data | answer |
|---|---|---|
| `handover.open` | `{reason?, port?, url_match?, selector?, until?, whole?, timeout_s?, wait?}` | the handover, below; with `wait`, answered only when it ended. The command's own call; `chat_id` is taken from its `DIVAN_CHAT_ID` |
| `handover.list` | `{}` | `{handovers: [handover]}` — the open ones |
| `handover.frame` | `{id, width?, viewer?}` | `{state, jpeg, w, h, frame, host, reason?, focus?}`, or `{state, same: true, frame}` when this view already has that picture, or `{state}` once closed. `viewer` is the asking view's own key (a card, a full screen, the card again after a reopen; a new one each time a view starts asking), so a new view of a still page is sent its picture; without it the view is the device, as for app builds from before it, and a device that has not asked for 3 s is sent the picture again. `w`/`h` are the region shown, in CSS pixels. `host` is the host of the page's address as it is when the picture is taken (a `blob:` page's is the one it was made on), `""` when it has none; a page that moves to another host is sent its picture again even when it looks the same, and clients name the page by this, never by its title. For a login or a code, `focus` is the focused field in 0..1 across the region and whether it is a password field (`{x, y, w, h, secret}`), or null; never its value |
| `handover.input` | `{id, actions, frame?, host?}` | `{ok}`. `actions`: `{type: "tap", x, y}`, `{type: "drag", points: [[x, y, ms], …]}` (0..1 across the frame's region), `{type: "text", text}` (at most 1024 characters an action), `{type: "key", key: "Enter"\|"Backspace"\|"Tab", shift?}` (`shift` with Tab goes back a field; a daemon from before it goes forward), `{type: "scroll", x, y, dx, dy}` (the mouse wheel at that spot, `dx`/`dy` in CSS pixels, at most 3000 each way; a daemon from before it ignores it). At most 20 actions a call; a client sends its calls one after another, since the daemon answers them side by side. `frame` holds a tap, a drag or a scroll to the picture it was made on; keys and text go to the focused field, so a client sends them with no `frame` and a call of only those is never refused for one. `host` is the `host` of the frame the person acted on: when the tab has moved to another host since, the call is refused (`stale_frame`) and a fresh frame is sent next. After a scroll the page is left where it was scrolled, rather than the focused field being brought back into the window, until a tap or a key |
| `handover.finish` | `{id, cancel?}` | the handover — the person says it is done (or gives up) before the page does |

A handover is `{id, chat_id, reason, url, title, state, outcome, created,
deadline}`; `state` is the desk's own (`open`, `solved`, `gone`, `cancelled`,
`timeout`) and `outcome` what the agent is told (`done`, `cancelled`,
`timeout`, null while open).

The `captcha.open`, `captcha.list` (`{captchas: [...]}`), `captcha.frame`,
`captcha.input` and `captcha.finish` requests are the same five under their
older names, and every handover is still announced with the `captcha` event
(`{what: "open"|"closed", ...handover}`, not durable) for app builds from
before the card. A handover in a chat is in that chat's event log as
`handover.open` / `handover.closed`, which is what the app draws its card from;
one with no chat (a check claude.ai put up during the computer's own sign-in)
has only the `captcha` event and a `captcha` push.

## Widgets

Every chat has an MCP server named `divan-widgets` (`daemon/divan/widgets.py`), and
its tools draw cards: `chart_display_v0`, `quiz_display_v0`,
`recipe_display_v0`, `message_compose_v1`, `weather_display_v0`,
`link_preview_display_v0`, `step_card_display_v0`, `options_card_display_v0`,
`comparison_card_display_v0`, `itinerary_display_v0`, `places_list_display_v0`,
`image_display_v0`, `translation_display_v0`. The server only checks the input
against the tool's schema; the card is drawn by the client from the
`tool.use` event's `input`. A client draws a call as its card only once its
`tool.result` has arrived and is not an error (the server has checked the
input) and every field the card reads has the type it reads; otherwise, and
when drawing the card fails anyway, it is the ordinary tool row. A card opens
links over http(s) only. A tap on an options card is sent as the person's
next message, the option's label as its text; whether a card was answered,
and with which option, is read from the next user message after it, so a card
from history is not open again. Nothing about a card is stored apart from the
call: it is drawn again from history. The agent is told to write a sentence
of text with every card; readers that draw no cards (`mcp_bridge`) get the
call as a compact text form (`widgets.as_text`).

## The ordering rule (clients)

The timeline is the durable events, in `seq` order. Live `text.delta`s go into a
temporary "streaming segment" bubble (`reset: true` clears or replaces that
segment's open bubble); when `message.assistant` arrives, that segment becomes
permanent. A `tool.use` closes the segment before it.

## The call

A spoken conversation with the computer (`daemon/divan/talk/`; the design and
its measurements are `docs/TALK.md`). It has a socket of its own,

    ws://<host>:<port>/talk?token=<token>

authenticated exactly as `/ws` is: the same token, the same doors (a tailnet
address, the link door's local port, the tunnel with its own devices), the same
`4401` for a token that is refused. `host.status` carries `talk: true` on a
computer where calls were switched on and can run; a client draws no call
button without it. A third call from one device is refused (`4429`), and a
call whose device is revoked is closed like any other socket of that device.

Two clients hold calls: the phone (`app/modules/talk`), and the web panel
(`web/src/lib/call.ts`; docs/TALK.md, "Calls in the web panel"). The panel
sends and plays `pcm16` and offers only that (`codecs: ["pcm16"]`): a page has
no Opus encoder every browser shares. Where it reaches the computer through
another one, it calls through `/peer/<id>/talk` on that one (see "the
gateway"). Everything below binds the panel as it binds the phone; where it
says "phone", read "client".

Text frames are JSON objects with a `t`; binary frames are audio, one codec
packet of 20 ms each:

    up    0x01 | u32 seq | u32 t_ms      | packet     16 kHz mono
    down  0x02 | u32 seq | u16 utterance | packet     24 kHz mono

`t_ms` is the phone's capture clock: milliseconds of audio since the call
began. The codec is Opus when both ends have it (`codecs` in `hello`, `codec`
in `ready`), else `pcm16` (little-endian samples). The phone sends audio
continuously while it is not muted; the daemon decides when the caller has
started, stopped, or spoken over an answer.

Phone to daemon:

| `t` | fields | meaning |
|---|---|---|
| `hello` | `{v: 1, kind: "general" \| "chat", chat_id?, lang, codecs, resume?}` | first frame. `lang` is the language the caller is expected to speak (`tr`, `en`); English is always understood too. `resume` is a call id from an earlier `ready`: the same call is taken up again if it is still alive (25 s after a socket is lost) |
| `first` | `{utt, ms, t_ms?}` | the first sound of utterance `utt` reached the speaker `ms` after the caller's last word (`eos_t` of that `utt`), on the phone's clock. Logged per call by the daemon. `t_ms`, which the web panel adds, is that moment on the capture clock; the daemon needs only `ms` |
| `played` | `{utt, t_ms?}` | utterance `utt` finished playing at `t_ms` on the microphone capture clock, including output latency. Voice confirmation must start after that time and belong to the same proposal. Older clients without the timestamp use a conservative 500 ms capture margin and may need to repeat an immediate answer |
| `confirm` | `{yes, id}` | the caller tapped yes or no on what is `pending`. `id` is that proposal's; a tap that names another, or none, is ignored |
| `stats` | `{...}` | the phone's own numbers for the call, sent before `bye` and written into the call log as they are |
| `ping` | `{n}` | answered with `pong {n}` |
| `bye` | | hang up |

Daemon to phone:

| `t` | fields | meaning |
|---|---|---|
| `preparing` | | the models are being loaded; `ready` follows |
| `ready` | `{call, codec, up_rate, down_rate, frame_ms, lang, resumed, v}` | the call is open; audio may flow |
| `state` | `{s}` | `listening`, `hearing` (the caller is speaking), `thinking`, `speaking` |
| `caption` | `{who: "you" \| "divan", text, final?, dropped?}` | what was heard or is being said. `dropped` names why something heard was not taken as speech for the computer (`noise_phrase`, `low_confidence`, `echo`, `too_short`, ...) |
| `utt` | `{utt, eos_t}` | audio frames tagged `utt` follow. `eos_t` is the capture-clock time of the last word this answers, or null when it answers nothing (a greeting, a read-back, a chat's answer told unasked) |
| `utt_end` | `{utt, cut}` | no more frames for `utt` |
| `hold` / `resume` | `{utt}` | the caller may be speaking over `utt`: stop playing but keep what is buffered; play on |
| `flush` | `{utt}` | the caller did speak: drop every buffered frame up to and including `utt` |
| `pending` | `{verb, title, text, chat_id, id}` | what the computer proposes to do and is waiting to hear yes or no to, in full: `verb` is `approve` or `deny` (`text` is the whole command, or the tool and file, the approval is for) or `stop` (a chat this call did not hand work to). Work handed to a chat is sent at once and never pending. `verb: null` when nothing is pending any more |
| `open` | `{chat_id, request_id}` | an approval that cannot be answered by voice: show it in the app |
| `pong` | `{n}` | |
| `error` | `{message}` | the call cannot go on; `bye` follows |
| `bye` | `{reason}` | `hangup`, `bye` (the caller said goodbye), `lost`, `engine`, `shutdown`, `revoked` (the device is no longer paired; the socket closes `4401`) |

Rules for a client:

* **Play by utterance.** Start an utterance once 40 ms of it are buffered or
  `utt_end` has come; the daemon sends faster than real time, so a stall on the
  network is absorbed by what is already here.
* **`flush` is not optional.** Audio the phone goes on playing after it is what
  makes a voice feel deaf.
* **Report honestly.** `first` and `played` are what the call's numbers and its
  safety rest on: `first` when a sample is at the speaker, `played` when the
  last one was. An utterance dropped by `flush` was not played and is not
  reported; the daemon ignores `played` for one it knows was cut.
* **Come back.** A socket that closes without `bye` is a network that blinked:
  dial again with `resume`, and keep the microphone open meanwhile.

### Dictation

The same socket and the same audio carry dictation into a text box
(`daemon/divan/talk/dictation.py`; docs/TALK.md, "Dictation"). A `hello` with
`mode: "dictate"` opens one instead of a call: nothing is said back, no
answering model is started, and the computer only sends words.

    {t: "hello", v: 1, mode: "dictate", lang, codecs, chat_id?, prompt?}

`chat_id` is the chat the words are for; its title and the computer's projects
are given to the recogniser as names to spell. `prompt` is a client's own list
of those names, the one `POST /dictate` takes, and stands in for the
computer's (its first 600 characters, as `POST /dictate` keeps them; the computer's own list is cut at 300): the web panel sends it, because it sees
the projects of every computer it is paired with. A device dictates into one
box at a time: a second dictation from the same device ends the first
(`replaced`). The computer does not take a dictation up again after a lost
socket: there is no `resume`, and a client opens another one and sends what
was not written down yet (below). It needs `talk: true` in `host.status`, like
a call.

The close code says whether to dial again: 1000 is over (`done`, a hang-up, a
second dictation from the same device) and 4401 is a device no longer paired;
1011 (the engine failed, or the peer behind a gateway went), 1012 (the daemon
is restarting) and a socket that closed without a code are a broken line.

The phone sends Opus; the web panel sends `pcm16` (a page has no Opus encoder
every browser shares) and offers only that. Where the panel reaches the
computer through another one, it opens `/peer/<id>/talk` on that one (see
"the gateway"). A panel whose `/talk` never says `ready` (no engine, one still
loading, a daemon from before dictation) writes the same audio down over
`POST /dictate` instead.

Phone or panel to daemon: audio frames as in a call (up, 16 kHz), and

| `t` | fields | meaning |
|---|---|---|
| `end` | | the microphone was tapped off. What is being said is finished at once; every final phrase follows, then `done` |
| `ping` | `{n}` | answered with `pong {n}` |
| `bye` | | stop now, without the last words |

Daemon to phone or panel:

| `t` | fields | meaning |
|---|---|---|
| `preparing` | | the talk engine is being asked for, and may have to load its models first; `ready` follows, after minutes at worst |
| `ready` | `{call, codec, up_rate, frame_ms, lang, mode: "dictate", v, open_ms}` | audio may flow; `open_ms` is how long the daemon took to open it |
| `state` | `{s}` | `hearing` while a phrase is being spoken, `listening` between phrases |
| `words` | `{n, text, final, eos_t?, dropped?}` | words of phrase `n` (1, 2, ... in the order spoken). `final: false` is a preview of a phrase still being spoken, replaced by the next one for the same `n`. `final: true` is the phrase's text, sent once and in order; `eos_t` is the capture-clock time its speech ended, and an empty `text` with `dropped` is a phrase that held no words (`noise_phrase`, `no_speech`, `too_short`, ...) |
| `done` | `{phrases}` | after `end`: every final has been sent; the socket closes |
| `error` | `{message}` | the dictation cannot go on (the talk engine is missing or of an older version); the socket closes |

Rules for a client: a final is never replaced, so text built from finals
stays as it is and only the previews after it change. Frames heard before
`ready` are worth keeping and sending once it comes, with their own `t_ms`:
people start talking at the start sound, not when the socket is up. Keep the
rest too, until a final's `eos_t` is past it: that is the audio written down
for good. When the line breaks, or eight seconds bring nothing though pings go
out every two, dial a new one, send what is kept (a ping with every second of
it, or a slow line that is getting through it looks dead), `end` after it if the
microphone is off already, and count the new line's phrases on from the
finals received; the preview that was cut is the new line's first phrase.

## HTTP: the LAN door

With `"lan"` in `bind`, `host.status` carries `lan: ["192.168.x.y"]` and the
phone dials that address before the tailnet one it was paired on. First it
asks `GET /lan/proof?device=<device_id>&nonce=<16-64 hex>`, unauthenticated;
the answer is `{proof: sha256(token_hash + ":" + nonce)}`, which only the
computer holding the token's hash can give and which the phone works out from
its token. A wrong or missing proof, and the token never goes to that address.
Never answered through the tunnel. A `hello` after a reconnect may add `via`
(`lan`|`tailnet`), `dials` and `fails` (`timeout`, `error`, `lan-timeout`,
`lan-error`, `lan-proof`) to `reconnect`; the daemon logs them.

## HTTP: pairing by the tunnel's sign-in

`POST /tunnel/pair`, no device token, answers `{t, d}` (a tunnel device's token
and id) only through the tunnel, for a request whose Cloudflare Access token
verified for a mail on `tunnel_access_emails` with team and aud set, and whose
`Origin` is `https://<Host>`. The device is one per mail and hostname, the same
on every call. Anything else is 404 (403 for another origin). See
[TUNNEL.md](TUNNEL.md).

## The link door

With `link = true` the daemon also listens on `port + 2` for TLS 1.3 with both
ends pinned at pairing (`divan pair --link`). A phone with no client
certificate may send one pairing line, `{code, pub}`, and is answered with
`{ok, device_id, token, cert, name, port}` or `{ok: false, error}`
(`bad_code`, `bad_key`). A phone with the certificate it was given gets a pipe
to the daemon's own port and speaks everything in this file through it
unchanged. The whole of it, with the pairing link's format, is in
`docs/LINK.md`.

The panel shows the same code as a QR code (`pair.phone`). And once, ever, a
computer whose door could pair a phone (it is open, and there is an address, a
relay or a tunnel to put in the link) and that has no phone paired opens a chat
by itself that says how: a durable `message.assistant` with `segment` 1000000
and `origin` `{kind: "pair_phone"}`, written without a turn and without a
push, titled and worded in the computer's `language`, else its `default_lang`
(`phone_chat` of `<lang>/daemon/server.json`). Its third step is a button the
panel draws under a message with that origin, which opens the code; a client
that does not know the origin shows the words. The chat's id is kept
(`phone_chat` in the `meta` table) once its message is in it, so a deleted or
archived one stays gone; a chat whose message could not be written is deleted
again, and the next start offers it once more.

## HTTP: uploads

`POST /upload` (multipart: `file`, `chat_id`), `Authorization: Bearer <token>`.
Returns `{path, name, size}`; `path` is then passed in `chat.send.attachments[]`.
Allowed extensions: png jpg jpeg gif webp heic pdf txt md json csv log · 25 MB.
Files stay under `~/.divan/uploads/<chat_id>/`. A HEIC picture, or one over
600 KB, is given to the model as a JPEG of at most 1600 px: `path` is that
copy, and `original` is the file as it was sent, kept beside it, which the
agent is told of. The attachment is sent on as it came back, `original` with it.

For a recorded note, `POST /upload?voice=1` returns the saved audio with
`transcribing: true` before decoding it. Pass this attachment to `chat.send`
with `use_transcript: true` only when the text is a placeholder for the voice.
The daemon accepts the message durably, then measures the waveform and
transcribes it in the background. Show progress on the received voice bubble
until `message.transcribed` arrives or delivery is cancelled or fails. The
recording stays playable when no words are found. Later sends in that chat
keep their order. Other uploads and older daemons return any transcript in
the upload response and need no later event.

`POST /voice-note?voice=1&id=<recording id>` (multipart: `file`) is for a
recording made while the app is not running, by the iPhone's Action button. It
opens a new chat with Hermes, sends the recording in it as above and returns
`{chat_id}`. `provider`, `model`, `effort` and `account_id` in the query are the phone's remembered choices for a new chat; one the computer no
longer offers is dropped. The same `id` again returns the same chat and sends
nothing. The model is told the message was spoken from outside the app, and the
end of its turn is pushed however quick the answer was.

## HTTP: files, both directions

`GET /files?path=<abs>&token=<token>[&download=1]` serves a file to a client.
Two kinds qualify: anything under the uploads folder (the phone sent it), and
anything the path policy allows — inside an allowed root, outside every denied
path, not a secret (`.env*`, keys, `.git/`, `.ssh/`, …). A third: a file in a
chat's own TMPDIR (`~/.divan/scratch/<chat_id>/`, which the policy otherwise
keeps out with the rest of the divan home), but only one that same chat's
messages carry as an attachment and only while it is still inside that chat's
folder after symlinks are resolved; another chat's folder, `scratch/` itself
and the rest of the home stay refused. `download=1` sets a
`Content-Disposition: attachment` so a browser saves instead of showing. Only a
picture, a recording, a PDF or plain text is ever shown; anything else (an HTML
page, an SVG) is an attachment whatever was asked, and every answer carries
`X-Content-Type-Options: nosniff` and, but for a PDF, a sandboxing
`Content-Security-Policy`: the panel shares this origin and keeps its tokens on
it. `/peer/<id>/files` holds a peer's file to the same rule.

The agent has no upload button. To show a file it writes the path into its
message as Markdown — `![caption](/abs/path.png)` or `[name](/abs/path.pdf)` —
and the daemon lifts every such path that the policy would serve, or that
lies in the answering chat's own TMPDIR, into
`message.assistant.attachments[]`, each `{path, name, size, kind, url}` with the
same shape as an upload. The text is left as written. A client shows images
inline and the rest as an openable chip; a client that does not know about
attachments still shows a readable path. At most 12 per message.

A picture also carries `view`: a copy of it kept under the uploads folder, which
`/files` serves whatever happens to the original. Draw a bubble from `view` when
it is there and fall back to `path`; `path` is still what the message says, what
a download opens, and what the text is matched against. Without this a chat
scrolled back to shows a file name where a screenshot was, because the agent
cleaned up after itself.

Generated views are immutable, addressed by their content and conversion version,
and published atomically. Replacing a source image creates a new view; existing
messages keep their copy. Stored attachments own views through either `view` or
`path`, including older stored references. Deleting the last referring chat removes
the copy; deleting one of several referring chats leaves it available to the others.
New references and deletion share an ownership lock. If the last owner was already
deleted, a send referring to the missing view returns `delivery_failed` and asks
the sender to attach the image again, before recording or submitting the message.

## HTTP: agent art

`GET /agent-art?name=<file>&v=<version>` with `Authorization: Bearer <token>`
serves one picture of a look: `name` is a plain file name `agent.looks` gave
(`doctor-face.png`, `head-avatar-3.png`), anything else is a 404, and a token
in the address is not taken. `v` is the version that list came with; it is only
there so a changed pack is a new address for every cache on the way. Served as
`image/png`, `Cache-Control: private, max-age=86400`. `/peer/<id>/agent-art`
is a peer's, relayed.

## HTTP: meetings

A meeting recorded in the panel and written down on this computer
(`daemon/divan/meeting.py`, `web/src/lib/meeting.ts`). Every route takes
`Authorization: Bearer <token>`, answers 503 where the computer has no
transcriber, 404 for a meeting it does not have and 400 for one it will not
take; `/peer/<id>/meeting/...` is a peer's, relayed. Each may be sent again: the
panel keeps what it recorded until the computer has said yes to it.

| Route | Body | What it does |
|---|---|---|
| `POST /meeting/start?id=` | `{title?, started_at?, participants?}` | Opens the meeting (`id`: 8-64 letters, digits and dashes, made by the panel), or renames it. `participants`, `[{key, name}]` from `GET /meeting/people`, are who is in the room: their names go to the models with what was said. |
| `POST /meeting/chunk?id=&seq=` | 16 kHz mono s16le PCM, at most five minutes | Piece `seq` (from 0). Pieces are written down in order, each once; a piece sent again is the same piece. An empty one stands for a piece the panel lost. |
| `POST /meeting/end?id=&pieces=` | `{ended_at?}` | Over at `pieces` pieces (absent: the ones here); the summary follows the last. Sent again, it retries a summary that failed. |
| `POST /meeting/speaker?id=` | `{speaker, name}` | Names a voice; a person's name is never written over by a guess. |
| `GET /meeting/list` | | `{meetings: [meeting]}`, the latest first. |
| `GET /meeting/get?id=` | | The meeting, with `lines` (`{speaker, start, end, text}`, seconds from its start) and `notes`. |
| `GET /meeting/people` | | `board.people`'s answer, from the company board this daemon reads (502 when its socket does not answer). With nobody but `you` in it, there is nobody to pick or share with. |
| `POST /meeting/share?id=` | `{people}` | Sends the minutes of a meeting that is written up and was recorded here to those people's keys (`board.minutes.share`); answers the meeting, `shared_with` grown. Never its audio or transcript. |
| `GET /meeting/pdf?id=&kind=summary\|decisions` | | The summary or the decisions as a PDF, made now, with the voices' names and the title as they are: `application/pdf`. 404 for decisions on a meeting written before it had any. |

A meeting is `{id, title, started_at, ended_at, status: recording | writing |
done, pieces, received, written, seconds, speakers: {"<n>": {name, by: guess |
person}}, summary, decisions, participants, shared_with, shared_by, failed,
chat_id}`. `decisions` is Markdown, `""` when nothing was decided and `null` on
a meeting written before it had any; `shared_with` the keys it was shared with;
`shared_by` `{key, name}` on minutes somebody else shared, which are a meeting
that is only read. Once it is over and written down, the summary is posted in a
chat of its own (`chat_id`), as a routine's report is, with the summary and the
decisions as PDFs, and that chat's agent is told where the whole transcript is.
Every daemon reads `board.minutes.inbox` every 30 seconds and brings what was
shared with its owner in the same way.

## Codex mapping

| perm_mode | approvalPolicy | sandbox |
|---|---|---|
| suggest | untrusted | read-only |
| auto-edit | on-request | workspace-write |
| full-auto | on-failure | workspace-write |
| bypass | untrusted (the daemon auto-approves anything not flagged dangerous) | danger-full-access |

## Gemini mapping

The Gemini tool is Google's Antigravity CLI, `agy` (Google stopped serving
Gemini CLI to individual accounts, Google AI Ultra included, on 18 June 2026).
It runs as `agy acp --disable-telemetry` (the Agent Client Protocol), one
process per chat, pointed at the account's folder with `--gemini-dir`; HOME
stays the person's, so the commands it runs keep their git, ssh and gh. It is
installed with Homebrew's `antigravity-cli` cask (`tool.install`, which also
clears the binary's "downloaded from the internet" mark: a first run that
waits for that prompt on the computer's screen holds every call, and a chat
whose agy does not answer `initialize` in 30 s says so). Its permission modes
are Claude's names, so the clients label them the same way; each model id
carries its thinking level, so there are no effort levels.

| perm_mode | agy session mode | who answers |
|---|---|---|
| ask | default | the phone, for every command and file write |
| accept-edits | default | the daemon allows file writes in the chat's folder and its scratch folder; the phone the rest |
| plan | plan | the daemon refuses everything but looking |
| bypass | default | the daemon, except the destructive list (as on Codex) |

Every session, new or resumed, is put in that mode with `session/set_mode` as
it opens, and one that cannot be is not used: agy starts a session in its own
"Auto" mode where Google offers it (which approves edits and commands itself),
and a resumed one keeps the mode it was saved with. An account Divan made has
agy set, at every start, to ask before every edit and command
(`toolPermission: strict`, the one setting Auto does not overrule, and
`agentMode: ""`), with no allow rules of its own and no telemetry; project
permission rules live in that folder too, not in a repository. The computer's
own agy is the person's and only read: a chat refuses to start it when it
approves tool calls itself (`toolPermission: always-proceed`, allow rules).
Nor is agy started on an account whose own agy folder would run code or
approve a call in every session on it: a hook in `config/hooks.json` other
than Ustabasi's guard (taken as Ustabasi's only in the form Ustabasi writes,
run by a root-owned interpreter from this repository's own
`ustabasi/ustabasi/agy_guard.py`), `antigravity-cli/hooks.json`,
`config/plugins.json` or `config/plugins/`, MCP servers in
`config/mcp_config.json`, or allow rules in its settings, `config/config.json`
or `config/projects/`. A chat's writes into that folder, and its commands that
name it, are refused.

So every command and file change comes to the daemon, which answers only ever
"allow once" (agy offers no other); "allow for this session" is kept by the
daemon. A call that only looks (agy's kinds `read`, `search`, `fetch`, `think`)
passes inside the chat's folder and its scratch folder and is asked about
elsewhere as the mode says. Every other call is first handed to the computer's
own Claude Code `PreToolUse` hooks (from its `settings.json` and
`settings.local.json`) as Claude Code would hand it: a command as `Bash` with
the folder it runs in as `cwd` (`run_command`'s `Cwd`, else the chat's
folder), a file change as `Write` or `Edit` once for each file it names (its
arguments' paths, its locations, its diffs' paths, a `file://` URI read as the
file; a change that names none is refused, as is one into agy's customization
folders), anything else under agy's own tool name. One that refuses, fails or
does not answer in time refuses the call. A session is opened with
`session/new` or reopened with `session/resume`, given the chat's model with
`session/set_model`, and handed the preamble, the chat's agent, the
computer's own `CLAUDE.md` (its `@` imports written out) and the project's
instruction files (`CLAUDE.md`, `AGENTS.md`, `GEMINI.md` of the folder and the
folders above it) in `_meta.antigravity.systemPrompt.append`.

agy is not started, and a running session is not given another turn, while
the chat's folder or any folder above it up to the repository's root (the
folder alone outside a repository; the chat's scratch folder too) has agy
customizations that run code: `hooks.json`,
`plugins.json`, `plugins/`, `mcp_config.json` or `mcp.json` in `.agents/`,
`.agent/`, `_agents/` or `_agent/`. agy loads those as a session starts, in a
folder nobody trusted as well, and a hook may answer a tool call itself. A
chat moved to another folder starts a new agy session there (a session keeps
the folder it was opened in), handed the chat's own log as on a move between
tools.

A Gemini sign-in is agy's `acp --login` on a pty: it prints Google's page,
takes the code its last page shows, and keeps the token in
`<folder>/.gemini/antigravity-cli/antigravity-oauth-token` (an account Divan
made is told to keep it there, `AGY_CLI_FORCE_FILE_TOKEN_STORAGE`, never in
the login keychain). When Google wants a new account verified (a phone number)
before Antigravity serves it, the sign-in sends a second
`account.login.prompt` with `verify: true` and that page as `url`, and ends
once `agy usage` answers; an account still waiting on that when the sign-in
ends reads as signed out (`logged_in: false`, the page beside its token) until
`agy usage` answers for it. Its plan is read with `agy usage --json` (no model
turn): the Gemini models' 5-hour and weekly buckets are the `five_hour` and
`seven_day` windows of `limits.get` and the pool.

## Accounts and tools

`expires_at` is when a sign-in has to be made again — the long-lived token's own
end, not the hourly one the tool renews by itself — and is `null` on a sign-in with
no end (a key), on a tool that keeps its credentials where the daemon cannot read
them, and on one that does not say. `null` is not "never expires": a client that
has no date says nothing about one rather than guessing.

| type | data | returns |
|---|---|---|
| `account.list` | – | `{accounts: [{id, provider, label, logged_in, detail, plan, imported, has_key, expires_at, shared_with, is_default}], sharing?: {people}}` — `sharing` only where `account.share` would be answered (see *Sharing a sign-in*). A CLI whose status command gives no answer (it times out, cannot be started, or prints no status) leaves an account with what it last said |
| `account.create` | `{provider, label, account_id?}` | account. `account_id` (the provider, `-` and hex) is a shared sign-in's id on the admin's daemon; `bad_request` when taken |
| `account.login` | `{account_id, method?, email?, api_key?}` | `{started, provider, needs_code}` — the prompt and result go **only to the asking device**, replayed to its new socket if it reconnects or submits after a drop. `method` is one of the tool's `login_methods` ids, the first by default |
| `account.login.submit` | `{account_id, code}` | – (Claude, and Gemini's `google` method: the code Google's page shows at the end) |
| `account.login.cancel` | `{account_id}` | – |
| `account.logout` | `{account_id}` | account |
| `account.delete` | `{account_id}` | – (chats bound to it are released) |
| `account.export` | `{account_id, cleanup_protocol: 1}` | `{provider, label, detail, credentials, cleanup_protocol: 1, cleanup_token}` — the stored sign-in. A tailnet device only: a tunnel device is answered `forbidden`, and so is the gateway (`/peer/<id>/ws`), which never relays it. See *Moving a sign-in* |
| `account.import` | `{account_id, credentials}` | account + `{verified, verify_error}` — who may ask, as `account.export` |
| `account.transfer_cleanup` | `{account_id, cleanup_token}` | `{cleaned: true}` — guarded local removal, same tailnet-only restriction as export |
| `account.forget` | legacy | Always `cleanup_failed` with an update/manual-review instruction; never deletes credentials |
| `account.share` | `{account_id, people?}` | `{account, failed: {name: why}}` — gives a token sign-in to the people of a shared Mac; see *Sharing a sign-in* |
| `account.unshare` | `{account_id, people?}` | `{account, failed: {name: why}}` — takes it back from them |
| `tool.status` | – | `{tools: [{provider, version, path, login_methods}], npm, brew}` — one row per provider in `host.models`; `brew`: Homebrew, which installs Gemini's agy |
| `tool.install` | `{provider, force?}` | `{provider, version, path}` — output streams |

## The account pool

Several sign-ins of one tool, driven as one. Off by default; `pool.set
{enabled: true}` turns it on. It is a mode, not a per-chat setting: with it on
every chat moves, and `chats.pool_pinned = 1` is the way out for a chat that has
to stay on one sign-in.

`pool.get` answers with both halves:

```
settings  {enabled, threshold, thresholds: {<window>: 0..1}, use_overage: "account" | "never", overage_by_account: {<account_id>: "account" | "never"}, reserve, order: {<provider>: [account_id, …]}, max_hops}
accounts  [{account_id, provider, label, blocked, window, until, utilization, on_overage, spending, step, margin, strict, unknown}, …]
```

`accounts` comes back in the order the pool tries them, which is `order` first
and then everything not named in it. An account is `blocked` when one of its
windows is at or past that window's line and has not reset since it was
measured. The line is per window — `thresholds` names the ones that differ,
`threshold` covers the rest — because the windows are not alike: `five_hour` is
held at 0.95 by default, since it refills several times a day and stopping
early there costs a couple of hours, while the weeklies sit at 0.99, where the
same 5% would be most of a working day. Pay-as-you-go rescues it — a sign-in that can spend past its plan
is reported `on_overage`, not blocked — unless `use_overage` is `"never"`. An
account nobody has run is `unknown`: it is tried, not assumed full.

Automatic account selection never picks a metered API account: not the pool,
not authentication recovery, not a Claude chat moving to Codex or Gemini, and
not even when the pool is off. There is no switch for it. OAuth setup tokens
remain subscription sign-ins. Selecting an API account for a chat by hand is
still supported.

`"never"` is the setting with money behind it, and it is decided **per sign-in**:
`overage_by_account` overrides `use_overage` for one account, so one can spend
past its plan while another never touches it. A sign-in under it reports
`strict: true`.

There is no flag that makes the CLI refuse overage — extra usage is an
account-level setting on Anthropic's side — so when an account *can* bill past
its plan and the user has said not to, the daemon is the only guard. Three
things make it one. This is a guard based on provider reports, not a hard
billing cap or a guarantee of zero overage between reports:

* `spending` (the tool's own `isUsingOverage`, read together with
  `overage_status`, as the CLI's own note says to) blocks the account on its
  own. It means paid usage is covering sends *now*, and no window reading makes
  that acceptable.
* A **margin**, sized by how coarsely this account actually reports. Readings
  arrive in jumps; the daemon records the widest jump one window has made
  between two consecutive readings (`step`) and holds that much back below the
  threshold (`margin`). Within one step of the line counts as over it. Until a
  step has been measured, `reserve` stands in for one (10% by default), and the
  measured one takes over when it is wider. This is the part that does not
  depend on a report arriving at the right moment — it bounds the only thing
  the daemon cannot see, which is what happens between two reports. The price
  is one step's worth of every window left unused.
* The interrupt comes before anything else. Choosing the next sign-in means
  asking the CLI whether it is still signed in, which is a subprocess; the
  running turn is stopped first and the session resolves where it goes after.

The same question is asked the same way whether a turn is about to open on an
account or is already running there. Being gentler on the running turn would
mean letting it continue into exactly the reading a new turn was not allowed to
start into.

None of this is load-bearing when extra usage is switched off on the account
itself: the platform refuses rather than bills, so a late move costs a dead turn
and not a cent (`overage_status: rejected` with an `overage_disabled_reason`).

A chat is moved at two moments:

* **before a turn opens**, which is free — nothing has been connected yet; and
* **while one is running**, on the `limits` report that crosses the threshold.
  The turn is interrupted, the chat is rebound, and the next sign-in is handed
  the chat's own transcript (the same recap a dropped session gets) plus a note
  saying it has walked into a turn already under way. Same model, same effort;
  a different context, so the move costs whatever the recap could not carry.
  Nothing queued behind the turn is lost.

Either way the chat's timeline gets a durable `account.switched`. The move
clears `provider_session_id`, as any account change does. When every sign-in is
spent the turn stops where it was interrupted, anything queued behind it is
dropped, and `pool.exhausted` says so on the timeline. Resuming on the spent
account would either be refused or — on a sign-in that bills past its plan — be
exactly the spending the pool was turned on to prevent. A blocked account with
no eligible alternative and no known reset also stops before a new turn starts.
After a bounded number of reset waits, a still-blocked account stops instead
of being retried through the block.

Only Claude reports plan windows, so only Claude can be moved before it hits a
limit; Codex and Gemini cannot be proactively moved on a plan-window report.
Authentication failures and explicit limit refusals can still trigger account
recovery.

When every Claude sign-in is spent for longer than `wait_under_s`, or with no
reset in sight, and the chat's own sign-in is recorded as spent (a refusal
nothing on record backs stops as before), a Claude chat moves to another tool
instead of waiting: one that
has never run to a Codex subscription, and one with a conversation (or with no
Codex to go to) to a Gemini subscription. The move is an `account.switched`
whose `provider` names the new tool. A chat that moves to Gemini, or that a
person switches to or from Gemini in its settings, is told on its next prompt
where the old tool's own transcript is (Claude Code's session JSONL; for a
chat leaving Gemini, whose agy keeps no transcript a model reads, the chat's
own log written out) and to read it before anything else, in place of the short
recap a dropped session gets. A chat of an agent does not move to Gemini.

### Moving a sign-in to another computer

When the browser flow cannot be finished from the phone, a sign-in can be moved
off a computer that already has one. **It is a move, not a copy:** Claude's and
Codex's CLIs use single-use refresh tokens — whichever machine refreshes first gets the new
token and the other copy dies (Codex says so outright: `your refresh token was
already used`). So the order is:

1. The phone calls `account.export` on the source computer, over a separate
   authenticated socket using the paired connection (the pinned local bridge
   for Link pairings), as it does for `account.list` and `account.transfer_cleanup`.
   The request must include `cleanup_protocol: 1`; the response must echo it
   and contain a nonempty `cleanup_token` before the phone imports anything.
   Older apps are refused before export. An older daemon may ignore unknown
   request fields, so the phone must check the response rather than assume support.
   Only a tailnet device may: a tunnel device (one made by `web --at`)
   is answered `forbidden` for both `account.export` and `account.import`, and
   the gateway refuses both without relaying them. The panel never moves a
   sign-in.
2. `account.import` on the target writes a candidate file with mode 0600 in a
   recoverable account-local home and makes the CLI issue **a real request**.
   Only a verified candidate replaces the stored credentials; failure preserves
   the old sign-in and every chat binding. Active chats or auxiliary calls owning
   that sign-in return `busy` before import verification; idle providers are closed
   and new calls fenced until installation and resume-ID invalidation complete.
   Quota-waiting chats retain their messages and recheck after replacement.
   Successful import, key and browser sign-ins preserve account bindings and
   clear active and cached resume IDs; the next session receives the chat's own
   recent transcript. An early quota recheck does not consume a reset retry.
   Candidate homes and their macOS Keychain items are removed after success or
   an unchanged rejected import. A potentially rotated token survives failures
   in `.divan-import`; retrying the same transfer verifies that latest copy.
   Browser login uses an isolated `.divan-login` home and only installs a matching
   identity. A failed installation retains a verified request marker so that the
   same login request can retry; incomplete or differently addressed attempts
   start a fresh login. Wrong-account login leaves the previous sign-in intact.
   Retry markers also identify the destination's previous sign-in: later
   replacements cannot resurrect an older staged token. Successful replacement
   removes superseded staging. A verified browser candidate survives a transient
   status-check failure. Explicit logout and source transfer cleanup remove both
   active and recovery credentials from files and Keychain.
   Installing a copied Claude sign-in also removes the target account's old
   Keychain item so it cannot override the new file. A failed removal restores
   the previous file and reports `cleanup_failed`. A locked or unavailable
   Keychain is not treated as an absent item. Setup tokens supplied through
   the environment do not create native OAuth credentials and do not require
   Keychain cleanup.
   `auth status` only reads the local file and
   will call a revoked token "signed in"; `verified` is what tells them apart.
3. If verification passes, the phone durably saves the source computer/account,
   target account, and opaque `cleanup_token`, then calls `account.transfer_cleanup`
   on the source. It never writes exported credentials to storage. The new RPC
   name is intentional: an older daemon might ignore extra guard fields on
   `account.forget`, but cannot accidentally execute this unknown method.
   No fallback to `account.forget` is allowed, including after a downgrade.
4. The source persists a receipt before returning export. It is scoped to the
   account ID, provider, credential paths and exact snapshots of **both** the
   file and native Keychain, not just the selected export blob or display email.
   The phone receives only a random opaque token; the daemon stores its hash.
   Login/import/logout/delete supersede pending receipts before any credential
   writer starts, even if a failed login restores identical credentials.
   Cleanup validates under the account-operation lock before cancelling a login
   or releasing chats, and rechecks the stores after draining chats. A refreshed,
   replaced, unreadable or unknown store fails closed with `cleanup_failed` and
   an instruction to keep the current login and review the transfer manually.
   A native CLI refresh is conservatively considered a change; this protocol
   does not attempt to infer token lineage from an account email.
5. A durable `cleaning` receipt precedes deletion. A retry may finish partial
   removal only if each remaining store still matches; absent stores are allowed
   only after cleanup started. Successful removal records `done` before replying.
   Completed receipts replay `{cleaned: true}` after restart without inspecting,
   cancelling or clearing a later login, including a lost-ACK retry. Receipt
   writes use atomic replacement and fsync. Each account keeps at most 64 recent
   receipts; evicted proof fails closed, never falling back to unguarded removal.
   Finished/superseded receipts discard credential snapshot metadata. Corrupt
   bookkeeping grants no cleanup authority and does not prevent a fresh login.
   This never revokes provider tokens.
   A failed Keychain deletion retains the receipt and reports failure, preserving
   the existing local-cleanup and verified-import rollback behavior.

Legacy pending cleanup without a token must never be upgraded by exporting the
current source login: it may be a different sign-in. Keep the pending record,
explain that the app and source daemon need updating, and have the user review
that old transfer on the source manually. Do not retry unguarded removal or
suggest provider logout, which can revoke the target's shared token. A failed
cleanup says nothing about whether the provider still accepts either copy.

`account.import` refuses to write into the computer's own (built-in) account: on
macOS that sign-in is read from the keychain, and the `imported` flag is not
kept for the built-in account.

Events: `account.login.prompt {account_id, provider, url, url_host, code, needs_code, expires_at, mail?, email?, finishing?, mail_error?, captcha_id?}`,
`account.login.done {account_id, ok, detail, error, retryable}`, `tool.install.output {provider, line}`.
Those three are **not durable** and go only to the device that asked.

Chat-to-account rules: an empty `chats.account_id` means the computer's own
account. If the account was removed the turn is refused rather than quietly
falling back to the default. Changing account resets `provider_session_id`,
because the transcript store belongs to one account's folder.

### The token method

Claude's first `login_methods` entry, `token`, runs `claude setup-token`: the same
page and code as a subscription sign-in (`needs_code`), but what the CLI prints at
the end is a token that works for a year, where a sign-in ends after 30 days. It is
kept as a pasted token is (`has_key`), with `expires_at` a year from when it was
made. It takes no `email`: the link goes to the client, a person approves it in
their own browser, and the code the page shows at the end is pasted back. (This
computer's browser does not drive it as it does a `subscription` sign-in: the
consent page waits on an invisible hCaptcha check that a driven browser does not
clear.) The token itself never leaves the daemon: no event, error or log line
carries it.

`setup-token` prints the token once. A token sign-in is refused with `busy`
before the page opens while a chat on the account is working (a turn, or its
naming, recap, review or note). A token that still cannot be kept when it
arrives (such a chat started meanwhile: `busy`), or whose check could not be
made (no answer in time, no connection: `login_incomplete`), is kept in the
account's own folder, readable by the daemon's user alone, and the next
`account.login` with the token method for that account tries it again without
opening the page (its `account.login.done` can come before the request's
answer). One the service refused is dropped. A sign-in made any other way
discards it.

Replacing a Claude sign-in (any browser method, `account.import`) keeps the
OAuth sign-ins of the account's MCP servers, which the CLI stores beside its
login.

### Sharing a sign-in

On a Mac where every person has a daemon of their own (docs/MULTIUSER.md), the
admin gives a token sign-in to the others with `account.share`: each person's
daemon gets an account with the same id and label, signed in with the token
(`divan-person account NAME --add ID LABEL`, the token on its stdin). A Gemini
sign-in is shared too: what goes is its Google refresh token, which Google keeps
valid across renewals, so the copies work side by side; the person's daemon takes
it with `account.import` (`{credentials: {refresh_token, token_type}}`), which
writes it out as agy's token file. Every
copy spends the same Google plan, and also carries the Google account's Cloud
access (the CLI's sign-in has the `cloud-platform` scope): `account.unshare`
deletes the copies Divan knows of, but only removing the CLI's access in the
Google account revokes the token. Both clients say so before sharing one.
`account.unshare` deletes that account from theirs (`--remove ID`). `people`
defaults to everyone `divan-person list` names; a name not among them is
`no_person`. Each person's daemon is asked separately: the ones it did not work
for are in `failed` with why, and `shared_with` on the account names the ones that
have it.

Only the admin may ask: the asking device is config.people's first name's (any
device where nobody is listed), and this daemon can run
`sudo -n /usr/local/sbin/divan-person list` — a person's daemon cannot, and one whose
user is on that list is a person's even where its sudo can. Otherwise `not_allowed`. Only a token or key the daemon keeps, or a Gemini sign-in, can be shared; a Claude or Codex browser
sign-in is `needs_token` (its refresh token is single-use, so two daemons with
copies sign each other out), and the computer's own account is `default_account`.

A person whose own account has the same name gets the shared one with a number
after it. `account.delete` of a shared account takes it back from everyone first,
and is `still_shared` (saying from whom) while that did not work for somebody.
Taking a sign-in back deletes their copies; it does not revoke the token, which
keeps working for its year for anyone who read it from their own config.

### Codex structured approvals

An `approval.request` whose `input.kind` is `mcp_elicitation` or `user_input`
requires a form, not a blanket command approval. MCP requests carry `mode: form`
and `requestedSchema`, or `mode: url` and `url`. Question requests carry `questions`.
Respond with `decision: allow` and `response: {content: {...}}` for MCP forms,
`{content: null}` after completing a URL request, or
`{answers: {questionId: {answers: ["chosen or typed answer"]}}}` for questions.
`deny` and `cancel` require no response. `allow_session` is not valid for forms.
Invalid answers leave the request pending so the client can correct them.
Answer values are forwarded to Codex but omitted from persisted `approval.resolved`
events. Unsupported forms produce a visible error and cancel the tool request.

### Delivery recovery

The daemon records each accepted user message separately from its execution
state (`held`, `pending`, `running`, `done`, `failed`, or `cancelled`). A failed
preparation of already accepted work stays terminal for that message ID across reconnects and restarts. An idle send refused before admission has no user event or delivery row and can reuse its ID; an unrelated send or restart cannot revive that unaccepted draft. Queued messages
remain unfinished until their own turn ends; tool traffic and earlier turn
completions cannot hide them. Startup handoff precedes fresh sends in the same
chat; unrelated chats remain available. A surviving
CLI keeps ownership only of deliveries matching its native request receipts
(Claude message UUID or Codex request ID). An idle CLI closes only matching
completed deliveries; unclaimed deliveries remain pending across another restart.
Holders from older versions lack these receipts, so uncertain deliveries are
retried rather than silently marked complete. A lost CLI's interrupted turn
gets at most one recovery attempt. Pending messages do not spend that attempt
until started. Stop cancels the current turn, queued deliveries and retry waits.
If provider connection setup is still pending, its completion cannot submit a
stopped attempt; the adapter checks cancellation before sending the prompt.

This guarantees idempotent acceptance and handoff, not exactly-once external
side effects: after a CLI dies mid-turn, recovery may repeat provider work whose
completion never reached the daemon.

## Read-only MCP bridge

The separate MCP bridge exposes `divan_list_chats`, `divan_read_chat`,
`divan_chat_result`, `divan_list_tickets` and `divan_ticket`. Every returned
string, including nested values and metadata, passes through the daemon's
secret masker. Text limits apply after masking.

`divan_ticket` keeps the queue's structured `verdict` (object, legacy text,
or null) and its `steps` shape: `{stage, round, at, ended_at?, outcome?, pid?,
model?, account?, note?}`. Verdict text leaves are limited to 4,000 characters;
step notes are masked before the queue shortens them to 120 characters.

### Runtime admission and cleanup

Each normal socket accepts at most 32 concurrent requests. Further requests receive
`busy` and can be retried after outstanding requests finish. Pings still answer;
normal and priority replies share the 1024-message outbox cap. Disconnect cancels
unfinished request handlers; work already handed to a chat keeps its own lifetime.

Up to four uploads stream concurrently. Four more can wait for a slot before
their request bodies are read. Further requests receive HTTP 503 with Retry-After.
An upload waiting 60 seconds for its next chunk ends with HTTP 408. The complete multipart body is limited
to 100 MiB plus 1 MiB overhead, including when Content-Length is absent or wrong.
The form accepts one `file` and an optional `chat_id`. Files are copied in bounded
chunks (100 MiB per file); dictation rejects an oversized body while reading it.
Peer HTTP uploads stream through the gateway
with a cap of 100 MiB plus 1 MiB multipart overhead; peer dictation uses the
same ten-minute PCM cap as local dictation.

Remote screen buttons belong to their connection. Disconnect, revocation, control
disable and shutdown release them. A held button also expires after 15 seconds
without pointer activity. Cleanup releases do not require control to remain enabled.

Manual and scheduled routine starts share three execution slots; a manual start
returns `busy` when they are occupied, and for a routine with a limit above 45
minutes also while two runs with such a limit are going. Pending report deliveries survive restart
and retry on scheduler ticks with backoff from 20 seconds to 15 minutes. At most
three deliveries run together, and retrying a run reuses its persisted chat event.
Conversation notifications use the fixed title `Divan` with generic status text.

The local Talk engine's `ready` handshake advertises `capabilities`, including
`confirmation-timeline-v1` for proposal IDs and capture-clock speech onset.
Engines missing this capability are refused with an update/restart error,
including after a build mismatch. Compatible builds may still share an engine.

Short-lived CLI helpers own a process group on POSIX and a kill-on-close Job
Object on Windows. The Windows bootstrap joins its job before launching the CLI;
cleanup retains descendants even after the initial process exits. Pipe drainage
and process waits have deadlines, including when a pipe never closes.

`captcha.input` accepts an optional integer `frame` from `captcha.frame`. When
supplied with a tap, a drag or a scroll in the call, it must still be in the
retained frame history; an expired, unknown or invalid identifier returns
`stale_frame` before sending any page input. A call of only keys and text is
not held to it. The next
normal frame poll resends the image even if its pixels have not changed. Clients
must wait for that refresh and must not automatically retry the rejected input.
Older clients that omit `frame` retain the current-box behavior.
