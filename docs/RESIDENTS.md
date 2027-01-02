# Resident agents

An agent in Divan used to be a prompt a chat was opened with. A resident agent
is the thing itself: it has a home chat that never resets, it can wake up on its
own, it decides whether what it found is worth interrupting the owner for, and
the app can always say what it is doing right now.

This is the plan, the reasons for it, and the tests that say when each part is
done. The research behind it (late 2026) is summarised in the first section so
the decisions can be checked against it.

## What the industry does

Four lab products and four open-source projects were read for this, as
mechanisms rather than as marketing:

- **Anthropic, Claude Duet** (one agent, one thread that never resets, a Tasks
  tab; a morning brief, a check of connected apps every few hours, recurring
  work created by asking in chat; an approval left unanswered does not stop the
  rest of the task). Claude Code's Dispatch, scheduled tasks and channels are
  the same ideas for developers.
- **OpenAI, dots** (one main conversation shared across every surface;
  delegated work runs as separate tasks you can watch, redirect and stop while
  you keep talking to the dot; saved schedules, opt-in event triggers, and the
  dot can decide by itself when to wake up again; a four-level rule table:
  act, act if pre-approved, ask, hand off).
- **xAI, Grok Bot** (a roster of up to ~50 named bots, each with its own memory
  and routines; the avatar's animation *is* the status: idle, thinking,
  working, waiting, blocked, done — a written status line was tried and
  dropped; a primary bot coordinates the others and offers work rather than
  doing it).
- **Meta, Muse** (one long conversation; after every background run the agent
  decides whether the result is worth surfacing, and "the bar has to be high";
  a permission checker outside the agent is the only authority on actions).
- **OpenBot** (CopilotKit's open copy of Duet and dots, MIT): routines with a
  15-minute floor and a daily cap, a check-in that ends `quiet` or `raised`,
  missed windows skipped and never replayed, and the best single prompt for the
  conversational front (`shared/orchestration.ts`: answer only short asks
  directly, everything else becomes a task, one line then the tool call).
- **nanoMuse** (GPL, design reference only): a proactivity level
  (off/low/default/high), quiet hours, a `[quiet]` marker, five avatar moods.
- **OpenClaw**: retired its separate heartbeat loop in favour of ordinary
  scheduled jobs with `activeHours` and `idleOnly`; persona files
  (`SOUL.md`, `IDENTITY.md`); messages that arrive during a run steer it.
- **Hermes Agent** (MIT, installed on this computer): the scheduler semantics
  Divan follows — at-most-once firing, catch-up grace, the `[SILENT]` contract
  and its matcher.

Papers that set the rules for when to speak first: *Proactive Agent /
ProactiveBench* (models raise false alarms half the time and fail to stay
silent), *PRISM* (speak only when expected acceptance clears the cost of a
false alarm), *Ask Less, Ask Better* (a small interruption budget keeps almost
all the value), Letta's *sleep-time compute*, and DeepMind's *Talker-Reasoner*
for the fast front and slow back.

## The decisions

These are the points every product above agrees on, taken as the standard:

1. **The agent is the object, not the chat.** Each resident agent has one home
   chat that never resets. Everything it does on its own lands there.
2. **Long work leaves the conversation.** The home chat stays free to talk;
   work runs in the background and reports back. On Claude Code this is the
   CLI's own background agents (already drawn by Divan as `bg`); runs of a
   routine are separate background chats.
3. **Three ways to wake up:** a schedule, an event, and a periodic check — and
   the periodic check is just a scheduled job, not a second loop (OpenClaw
   retired theirs).
4. **An agent sets its own routines, and more are made by asking.** Its first
   run is spent deciding what somebody in its place would check, and
   setting it (`divan routine add`). Until 2026-12-01 routines were only made
   by asking, and an agent nobody had asked anything of never woke up. Duet
   ships its brief and its check of connected apps switched on; here the agent
   picks, because what is worth checking depends on what it was made for. All
   of them are listed, paused and deleted in one place.
5. **Silence is the default and is machine-checked.** A check ends with the
   literal `[SILENT]` when nothing clears the bar; the run is still recorded,
   nothing is delivered. Failures are never silent.
6. **A proactive message is a normal message in the home chat plus a push**,
   sent when something is finished or something needs the owner.
7. **Offers, not actions.** Reading and drafting are free; anything outbound
   still goes through Divan's approvals, which already exist.
8. **Guard rails are code, not prompt:** a five-minute floor on checks, a cap
   on enabled routines, a daily cap on reports, quiet hours, a proactivity
   level, failure streaks that switch a routine off.
9. **Presence is a state, not prose:** idle, thinking, working, needs you,
   has news, failed, resting (quiet hours), paused. The app draws it on the
   agent's avatar.
10. **The voice call is a call into the same home chat**, and background work
    carries on during and after it (Divan's live voice session already works
    this way: a fast layer answers, work is forwarded to the chat).

## The map

```mermaid
flowchart LR
  subgraph Phone
    R[Roster: agents with presence]
    H[Home chat]
    V[Voice call]
  end
  subgraph Daemon
    S[Scheduler: routines, quiet hours, caps]
    X[Run: background chat per fire]
    J{"[SILENT]?"}
    D[Deliver: message in home chat + push]
    P[Presence]
  end
  H -- "divan routine add" --> S
  S --> X --> J
  J -- yes --> Q[Recorded as quiet]
  J -- no --> D --> H
  X --> P --> R
  V --> H
```

| Part | Where it lives | Reuses |
|---|---|---|
| Identity, persona, look | `agents.py` (header: name, label, glyph, color, picture) | as is |
| Resident state: home chat, proactivity, quiet hours, paused | `residents.py`, `residents` table | `chat.create`, the account pool |
| Routines and their runs | `residents.py`, `routines` + `routine_runs` tables | the session layer, held CLIs |
| Silence matcher | `residents.is_silent` | a port of Hermes Agent's matcher (MIT) |
| Delivery | durable `message.assistant` in the home chat with an `origin`; a push only when the run marks its report `[PUSH]`, the chat's title over the start of the report | `push.py`, the list's lights |
| What the agent knows of its own reports | a block put in front of its next message | `session._turn` |
| Presence | `residents.presence`, `agent.presence` event | chat status, `bg`, run rows |
| The agent's hands | `divan routine` from the chat's shell | the CLI's `_protocol`, `DIVAN_CHAT_ID` |
| Fast front in voice | `voice.py`, as is | — |

## Phases

1. **The backbone (this branch).** Resident agents with a home chat; routines
   with the full scheduler contract; `[SILENT]`; delivery and push; presence
   over the protocol; `divan routine` for the agent; the resident preamble.
   Testable on the phone app as it is today: reports arrive as messages in a
   chat, with a push.
2. **The roster and the home screen.** On the desktop panel first. Agents are
   drawn as Skola Labs' Evren students rather than abstract avatars: the pose
   is the state (facing you, writing, back turned at the desk, walking to you
   with news). (A doctor and an engineer that grew through four stages with
   the work done were tried on 2026-12-01 and taken out: a counter that
   looked like progress and meant nothing.) An agent's
   sheet holds its routines, recent runs, how forward it is and its quiet
   hours; an agent is made on the panel with a name, a character, a
   personality, and settles in by itself. The phone follows.
3. **Events and briefs.** Mail (the IMAP sign-in already in the keychain), the
   board, webhooks.
4. **Voice per agent.** A call opened on an agent is a call into its home chat;
   each agent may carry its own voice. The live session's fast layer learns the
   state of the agent's runs from the same presence record.
5. **Many agents together.** A primary agent that coordinates the others,
   per-agent memory, a sleep-time job that tidies memory while idle. The
   memory is there (`agent_memory.py`, docs/hermes.md): each agent's own
   notes and the owner's shared profile, kept by Hermes Agent's memory, the
   review after a turn for every agent's chats, and a nightly digest of the
   owner's day into each agent's notes, run as a hidden routine.

Deliberately out of phase 1: event triggers, a separate task model beside the
CLI's own background agents, group chats between agents, per-agent voices, and
any change to the phone app's build.

## Acceptance criteria

Phase 1 is done when each of these holds, each with a test that fails without
the code:

1. A check that finds nothing (`[SILENT]`, bare `SILENT`, `NO_REPLY`, the
   marker on its own first or last line, a damaged `[SLENT]`) delivers nothing
   and is recorded as `quiet`; a marker inside a sentence is delivered.
2. A run that reports puts exactly one message into the agent's home chat and
   sends one push; the same occurrence never delivers twice, across a restart
   too.
3. A failed run is recorded as `failed` and says so once per failure streak;
   ten failures in a row switch the routine off with one last message. A
   one-off that fails says so at once and is tried again twice, and giving
   up is said too.
4. After downtime, a missed occurrence inside the grace window fires once;
   outside it, it is skipped with one `skipped` row, never replayed N times.
5. No check runs inside quiet hours; a `task` routine (one the owner asked for
   at a time) runs regardless.
6. Proactivity `off` stops checks and leaves tasks running; `paused` stops
   both.
7. A check is refused below the five-minute floor, and an agent cannot hold
   more than twenty enabled routines; the same rules apply when the agent
   creates them.
8. Past the daily cap, a check's report is recorded but not delivered.
9. The agent's next turn in its home chat is told what was delivered there
   since its last turn, once.
10. Presence moves through idle → working → has news → idle as a run starts,
    reports and is read, and through needs-you when a run waits on an approval.
11. `divan routine add/list/pause/resume/rm/run` works from inside a chat and
    binds the routine to that chat's agent.
12. Nothing here sends message text in a push: the banner names the agent, not
    what it said.
13. An agent with a home settles in once: what it sets then is at most four
    recurring checks an hour or more apart, from that run only; a failed run
    comes back by itself, and an agent that is paused or told not to speak up
    is left alone.
