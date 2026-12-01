# The shared voice engine

One process per computer that holds every model a live call needs, used by every
daemon on that computer over a unix socket. Optional: a daemon that cannot reach
it does everything the way it did before (whisper in its own process, the Claude
CLI for the conversation).

Code: `daemon/divan/voice_engine.py` (the engine), `daemon/divan/engine_client.py`
(the daemon's connection), `voice.LocalBrain` and the turn rule in
`daemon/divan/voice.py`. Tests: `daemon/scripts/test_voice_engine.py` (no models),
`daemon/scripts/test_voice.py --real --engine SOCKET` (real models).

## Why

[voice-quality-results.md](voice-quality-results.md) measured 3.55 s median and
7.5 s p95 from the end of speech to the first audible word, and one stage caused
it: the fast layer's first token through the Claude Code CLI (1.7 s median, 6-9 s
tail). On a Mac several people share, each daemon also loaded its own whisper
(2.5 GB for both models) and two callers fought over one GPU.

## What it serves

| request | model | measured on an M2 Max |
|---|---|---|
| `stt` | whisper small (the reply's words), large-v3-turbo (what an agent gets) | about 0.1 s and 0.3 s for a 3 s phrase |
| `turn` | Smart Turn v3.2 (pipecat-ai, BSD-2, ONNX on the CPU): is the sentence finished? | about 10 ms |
| `chat` / `prefill` | a local MLX model, `mlx-community/Qwen3.5-9B-4bit` by default (`--llm`) | first token about 0.1 s once the state is computed |

All models are loaded once, at start, and kept in memory (about 6 GB for the
language model and 2 GB for whisper).

## How a call uses it

- **Turns.** After 200 ms of quiet the turn model hears the utterance. A finished
  sentence is answered at once and committed after 1.5 s of quiet instead of 2.5 s;
  an unfinished one waits 1.2 s before an answer is started. Without a verdict the
  old fixed rule (0.7 s, 1.8 s after a joining word, 2.5 s commit) applies unchanged.
- **Questions are answered locally, requests go to the CLI.** The local model gets
  no tools and cannot act. A turn the language pack's patterns read as a request
  (`act`, and the chat call's `request`) goes to the CLI layer (`FastLayer`) with its
  tools and the same commit gate as before; so does a short reply right after such a
  turn, and every turn when the engine is down or busy. Actions wait for the commit
  anyway, so the CLI's slower first token is not what the caller waits on there.
  A 9B model was measured choosing actions itself and was not safe: told in prose it
  claimed actions it had not taken, made to decide first it acted on questions.
- **The state is computed while the caller speaks.** At the onset of speech the
  daemon sends the conversation and the state snapshot as a look ahead
  (`prefill`, `open_end`); at the turn only the caller's words are left. Running
  turns are counted in minutes, so a state that has not changed is not sent again.
- **Conversation cache.** The engine keeps snapshots of each conversation's model
  cache, taken where the next prompt will part from this one; a turn starts from the
  longest snapshot its prompt begins with. A reply cancelled because the caller kept
  talking costs nothing to forget.

## What the local model is told

The local model is a 9B model with thinking off, so how the state is put to it
matters as much as the rules. `voice.local_view` is the snapshot as it reads
it: without the line telling the CLI layer to act by number, without each
session's own spend (asked how long a session had been at it, it read the
dollars out), with "idle" said as "done and idle" (it was taken for
"waiting"), with a session's quoted words marked as that session's "I" (it
said "I archived 42 cards" as its own), and with one closing line on what is
not known here (a calendar question got "no meeting tomorrow"). The queue
section starts with its counts. Decoding is greedy: at 0.3 the same question
on the same state was right on one call and wrong on the next.

`scripts/voice_bench/answer_quality.py` measures it: multi-turn scenarios over
general and chat-call states, built through `call.snapshot` and
`voice.chat_state`, run through `LocalBrain` on the engine with a stand-in CLI
layer that only records what it was handed, and judged per answer (correct,
short, natural, no English beyond developer words, no claimed action, no title
read out). The cases are the language pack's, since they are in the caller's
language. On 2026-12-01 (Qwen3.5-9B-4bit, 49 Turkish answers tuned on, 16 held
out): 51 % to 69 % of answers passing every criterion on the first set, 69 %
to 94 % on the held-out one; first token unchanged at about 0.11 s.

## Several callers at once

MLX is not thread safe, so one thread runs every model and a scheduler picks the
next step: the reply's transcription first, then whatever a caller is waiting on
(an answer before its first clause, or the look ahead it starts from), then
turbo's transcriptions (never held more than 0.35 s), then everything else round
robin, a prompt 96 tokens at a time. Past three answers at once (two per daemon)
the engine answers `busy` and that turn goes to the CLI.

## Running it

```sh
divan voice-engine [--socket PATH] [--llm REPO|none]
```

The socket defaults to `/Users/Shared/divan/voice-engine.sock`
(`DIVAN_VOICE_ENGINE` moves it, for daemons too). The engine makes that folder
its own and closes it to everyone else; `DIVAN_VOICE_ENGINE_GROUP` names a group
that is let in through an ACL entry (on a shared Mac, the group every person's
account is in). A daemon uses the socket only if the socket and its folder belong
to itself, root or a macOS administrator and the folder is writable by nobody
else, so no other account can put a fake engine in its place.

It exits on its own when its code changes on disk and nobody is talking; run it
under launchd with `KeepAlive` so the new code starts, and as an `Interactive`
job, since launchd otherwise clamps it to Utility QoS and a busy computer
answers late:

```xml
<key>ProgramArguments</key>
<array><string>/path/to/daemon/.venv/bin/divan</string><string>voice-engine</string></array>
<key>EnvironmentVariables</key>
<dict><key>DIVAN_VOICE_ENGINE_GROUP</key><string>divanpeople</string></dict>
<key>KeepAlive</key><true/>
<key>RunAtLoad</key><true/>
<key>ProcessType</key><string>Interactive</string>
```

## Measured (2026-11-30, M2 Max 32 GB, Qwen3.5-9B-4bit, synthetic Turkish voice)

Through the daemon's own voice session on a loopback socket (`test_voice.py --real
--engine`, 22 turns, requests answered by a stand-in CLI layer):

- End of speech to the first `voice.say` on questions: **0.71-0.78 s median** (before:
  3.55 s to audible, CLI path). Every turn committed once and whole, silence made
  no turn, nothing of a cancelled turn was said. Turbo's words: 2.7 % WER.
- Two callers talking at the same moment, end of speech to the answer's first
  token: 0.29 s median, 0.39 s p95 (one caller: 0.32 s / 0.37 s).
- Routing of 20 Turkish requests and questions: 20 right, no spoken claim of an
  action.

Not measured here: the phone (EMA and the network add their share), and the CLI
layer's own timing for requests, which is unchanged.
