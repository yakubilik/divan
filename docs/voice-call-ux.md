# The live call, walked through as a caller (2026-12-01)

The streaming call (`docs/voice-session.md`) after the shared voice engine
(`docs/voice-engine.md`) made questions answer about 0.5-0.8 s after the caller
stops. This walks the whole call from the phone, lists where it still feels
like software rather than a person on the line, and says what was fixed and
what waits for a decision. Code: `app/app/call.tsx`, `app/src/voice-session.ts`,
`app/src/live-call.ts`, `daemon/divan/voice.py`.

## Friction, step by step

| # | Moment | What the caller got | Status |
|---|---|---|---|
| 1 | Tap Call | EMA was loaded *before* the ringback: on a first call, silence between the tap and the ring | Fixed: the voice is chosen while it rings |
| 2 | Pickup click to greeting | Microphone start, `voice.start` over the network, then the greeting's synthesis, one after another: a gap after the click on a slow line | Fixed: the greeting is synthesised while the session opens and plays as soon as it is up |
| 3 | Greeting | The button said "Listening" while the phone was talking | Fixed: "Speaking" while the greeting plays |
| 4 | Computer without the streaming call | Rang twice (the streaming attempt, then the older call) | Fixed: the older call goes on after the first ring |
| 5 | Call refused by the computer (no recogniser there) | "The microphone stopped" | Fixed: the computer's own reason |
| 6 | Waiting for an answer | Labelled "Asking…" | Fixed: "Thinking…" |
| 7 | A request on the general call | The CLI layer takes 1.5-3 s to call its tool and another model turn after it; the "OK" was timed from the action's start, so it never covered that wait: 2-4 s of silence, then "Started a new chat" | Fixed: the acknowledgement is timed from the commit (0.5 s) and said as soon as the turn is known to be an action |
| 8 | After the "OK" | The screen said "Speaking" through the silence until the result | Fixed: back to "Thinking…" once the "OK" has played |
| 9 | A long agent turn | A progress line every 20 s for its whole length (15 lines in 5 minutes) | Fixed: 20 s, 40 s, then once a minute; from 20 s again for the next turn |
| 10 | An error (recogniser failed once) | The warning stayed on screen for the rest of the call | Fixed: cleared when the next turn starts |
| 11 | Network drop while a chat works | Back as "Listening", although the chat was still working | Fixed: the daemon's state on resume is kept |
| 12 | Network drop mid-sentence | The words were lost silently; the caller waited for an answer that was not coming | Fixed: the resumed call asks them to say it again |
| 13 | Phone that talks to two computers | Connecting to the one without a Turkish pack wiped the Turkish lines and EMA's lexicon (kept file included) until it went back to the other | Fixed: an empty answer never replaces a pack (`lang.ts`, app and web) |
| 14 | First screen of the general call | Said it "cannot start work"; it can (start, send, approve, stop) | Fixed copy |
| 15 | Big button during a live call | Pressing it does nothing; there is no mute | Proposal (visual) |
| 16 | Under the button | "answered 0.8 s after you stopped" after every turn: a bench readout, not a caller's information | Proposal (visual) |
| 17 | The acknowledgement lines | The third one says "passing it on", also for stop, approve and new work | Owner: wording lives in the language pack |
| 18 | Ring, then session | The session only opens after the 2 s ring; it could open during it if the ring played through the call's own player (echo-cancelled), so the greeting follows the click at once | Proposal (native audio change, needs a phone to test) |
| 19 | An action's result | Executed only after the CLI layer's trailing model turn ends (0.5-1.5 s of nothing) | Proposal: execute once committed and the intent is in; needs care with several intents in one turn |
| 20 | Engine down | Questions fall back to the CLI layer: 1.5-3 s of "Thinking…" with nothing heard | Accepted for now; the acknowledgement is for actions only |

Barge-in, the turn rule, transcript dimming of provisional words, hang-up and
calling again were walked and are fine as they are.

## Visual proposal (not built; needs approved reference screens)

What the three reference apps do, as of late 2026:

- **ChatGPT voice.** One audio-reactive shape (the blue orb) is the whole
  state: it breathes while listening, follows the caller's voice while they
  talk, shimmers while thinking and moves with the reply's own loudness while
  speaking. No status words. Two or three round buttons at the bottom: mute,
  (camera / screen), and a red end button. The transcript lives in the chat,
  not on the call screen. Interrupting is just talking; the orb snaps back to
  the caller's voice.
- **Claude voice mode.** A soft animated mark in the middle, the reply shown
  as large captions that build up as it is spoken, a small "listening" hint,
  and the same pair of controls: mute and end (and a transcript toggle).
- **Gemini Live.** A glowing gradient band at the bottom edge that reacts to
  both voices, captions optional, and a row of controls: hold, camera, screen
  share, end. "Hold" pauses the call without hanging up.

What they share: motion driven by the real audio level carries the state;
words are captions, not labels; two controls (mute, end) are always in the same
place; no timing or model readouts.

What I would change on Divan's call screen, for a decision:

1. Replace the 190 pt labelled circle with an audio-reactive shape driven by
   the microphone level (hearing) and the player's level (speaking), breathing
   when listening, a slow shimmer when thinking. The state word becomes a small
   caption under it.
2. Bottom bar: mute (the microphone stays open for barge-in but sends nothing)
   and end, fixed positions; route (speaker / earpiece) as a third.
3. Captions: the last exchange large (the caller's words dim until committed,
   then the reply as it is spoken); the full transcript behind a swipe or a
   toggle, since everything is also written in the chat.
4. "Working": a compact card naming the chat that works and its latest progress
   line, tapping it opens the chat.
5. The latency readout and the voice/EMA line move into the voice settings
   sheet.

## Assumptions made tonight

- Acknowledgement after 0.5 s from the commit: a result that is already in by
  then (a send to a chat takes ~50 ms) is said without an "OK" first.
- A dropped line is worth asking about again when the caller had at least
  0.4 s of speech, or the recogniser had already heard words, and nothing was
  committed.
- Progress back-off caps at one line a minute; approvals and the agent's reply
  are never held back by it.
- An empty `lang.get` answer keeps the packs; a non-empty one still replaces
  them (so a newer pack on either computer wins).
