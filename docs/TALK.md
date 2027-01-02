# Talk: a spoken conversation with the computer

You phone your computer and talk to it as you would to a person: small talk,
a quick question, what is running and what each chat is doing. Work that
needs tools or time is handed to a chat in the background, at once, and the
conversation goes on; when the chat answers, the call tells you at the next
pause, and you can ask about what it found. Allowing or denying an approval,
and stopping a chat the call did not start, are read back and need a yes. It
answers out loud, its first words about a second and a quarter after yours on
this computer, and you can talk over it.

This is the design, what it was chosen over, and the numbers both rest on.
Everything was measured on the computer it was built for (Apple M2 Max, 32 GB,
macOS 26), on 2 and 4 December 2026; the wire format is in `docs/PROTOCOL.md`
("The call"), the code in `daemon/divan/talk/` and `app/modules/talk/`. The
web panel places the same calls from a browser ("Calls in the web panel").

## The shape

```
phone (app/modules/talk, Swift)                 computer
┌──────────────────────────────┐   one WebSocket, /talk    ┌────────── daemon ──────────┐   unix socket   ┌──── talk engine ────┐
│ mic → echo canceller → 16 kHz│ ── Opus, 20 ms frames ──▶ │ auth, relay, policy:       │ ──────────────▶ │ voice activity      │
│ speaker ← playout buffer     │ ◀─ Opus, 20 ms frames ─── │ what a voice may do        │ ◀────────────── │ end of turn         │
│ numbers: end of speech →     │    JSON: captions, state  │ the answer: one warm Claude│  words; answers │ speech recognition  │
│ first sound, per answer      │                           │ per-call log               │  a clause at a  │ speech synthesis    │
└──────────────────────────────┘                           └────────────────────────────┘  time           └─────────────────────┘
```

Three decisions carry the rest.

**All audio on the phone is native.** Microphone, echo canceller, codec,
socket and playout buffer live in one Swift module and never touch the
JavaScript thread; the screen is told what to draw and may be as slow as it
likes.

**One WebSocket, through the doors the app already has.** `/talk` is
authenticated exactly as `/ws` is, so a call works wherever the app works: on
the tailnet, through the link door, and through a Cloudflare tunnel. The web
panel is a call client on the same socket, and its gateway relays a call to
a computer it reaches as it relays that computer's `/ws`.

**The models that hear and speak are a process of their own.** The talk
engine owns them and nothing else; the daemon starts one on the first call and
lets it leave after fifteen idle minutes, or uses one somebody runs for the
whole computer (`divan talk-engine --socket …`, `talk_engine = "…"` in
`config.toml`), so three people's daemons on one Mac load the models once and
queue for the GPU instead of fighting over it. **What to answer is the
daemon's**: Claude, on its owner's own sign-in, one warm process per call
(below), so a shared engine shares nobody's subscription.

## What was chosen, and over what

### Transport: WebSocket carrying Opus

The phone reaches the computer two ways, and they do not carry the same things.

| | Tailscale | Cloudflare tunnel (link door) |
|---|---|---|
| carries | anything: it is WireGuard over UDP | HTTP and WebSocket only |
| UDP media (WebRTC) | yes, peer to peer | no: a tunnel's public hostname proxies HTTP; UDP needs Spectrum (Enterprise) or a TURN relay |

Cloudflare's own documentation says Tunnel supports WebSockets and its public
hostnames carry HTTP ([Tunnel FAQ](https://developers.cloudflare.com/cloudflare-one/faq/tunnel/),
[Spectrum limitations](https://developers.cloudflare.com/spectrum/reference/limitations/));
`docs/LINK.md` is built on the same fact, and the link door is a byte pipe once
the certificates match (`link.py`, `_pipe`), so a second WebSocket path passes
it unchanged.

So WebRTC would need, for the tunnel path, a TURN relay with a public address:
Cloudflare Realtime TURN or a server of one's own. Both are a paid service or a
new public port, which this build was told not to set up. LiveKit and Pipecat's
WebRTC transports have the same requirement and add a media server besides.
**Rejected: WebRTC, LiveKit (self-hosted or cloud), a TURN relay.**

What WebRTC would have bought is its behaviour under loss: a late packet is
skipped, not waited for. That matters for two people talking. It matters much
less here, for a reason that is specific to talking to a machine: **the
computer speaks faster than real time.** Speech is synthesised at about four
times real time and sent as it is made, so a second into an answer the phone
is holding several seconds of it, and a stalled TCP connection stalls nothing
the caller hears. In the other direction the daemon measures silence in audio
time, not arrival time, so a burst of late frames delays the answer by the
stall and corrupts nothing. The measurements below are the evidence.

Opus, not PCM, because of what a lossy path can carry. At 5 % loss and 380 ms
round trip a TCP stream sustains about 1460 B / (0.38 s × √0.05) × 1.22 ≈ 21 kB/s
(Mathis); 16 kHz PCM is 32 kB/s and would fall behind for good, Opus at
about 25 kbit/s is 3 kB/s. The system's own Opus codec is used on the phone
(`AVAudioConverter`) and libopus itself on the computer, called directly from
where the system has it (`brew install opus`); nothing is bundled, because the
binding tried first (PyAV) ships an FFmpeg that links GPL encoders. A computer
without libopus holds its calls in PCM, which both ends always speak: fine on
a good line, and too much for a bad one, so install it.

Sources read: [LiveKit, "Why WebRTC beats WebSockets for voice AI"](https://livekit.com/blog/why-webrtc-beats-websockets-for-voice-ai-agents);
[BlogGeek.me, "WebRTC for Voice AI"](https://bloggeek.me/voice-ai/); a
developer's A/B of the two transports that found the transport under 5 % of
total latency ([dev.to](https://dev.to/nick_lackman/i-tested-our-websocket-audio-pipeline-with-webrtc-heres-why-i-switched-it-back-3g1j)).

### Speech recognition: Whisper large-v3-turbo, whole context

150 Turkish and 60 English utterances from FLEURS (real speakers, the shortest
in the test split), in three conditions: as recorded; "phone" (pink noise at
15 dB, Opus 16 kbit/s); "noisy" (four other speakers talking at 8 dB, Opus
16 kbit/s). Word error rate after Turkish-aware normalisation; latency is the
median for one utterance on this machine.

| Model | runs on | clean | phone | noisy | ms | verdict |
|---|---|---|---|---|---|---|
| **Whisper large-v3-turbo** (MLX, MIT) | GPU | **6.6** | **9.8** | **14.6** | 343 | chosen |
| Qwen3-ASR 1.7B 8-bit (MLX) | GPU | 9.0 | 14.7 | 18.8 | 361 | worse and no faster |
| ufakzeka-kulak, 31.6 M FastConformer-TDT (sherpa-onnx) | CPU | 12.1 | 16.2 | 27.4 | 70 | fast, falls apart in noise |
| Nemotron 3.5 ASR streaming 0.6B (MLX) | GPU | 14.0 | 20.2 | 30.6 | 720 | streaming, and wrong twice as often |
| Qwen3-ASR 0.6B 8-bit (MLX) | GPU | 16.0 | 24.5 | 31.1 | 186 | wrong too often |
| Whisper turbo, English set | GPU | 4.2 | 5.6 | 6.5 | 324 | the same model serves both languages |

"Wrong hearing" was a complaint, so accuracy decides, and nothing measured is
close. Not measured, and why: Parakeet v3, Canary v2, Voxtral Realtime, Kyutai
STT, Cohere Transcribe and Moonshine have no Turkish; Apple's on-device
recogniser would have needed a system permission prompt on this Mac; the
Turkish fine-tunes of Whisper report a point or two of gain on read speech
([selimc/whisper-large-v3-turbo-turkish](https://huggingface.co/selimc/whisper-large-v3-turbo-turkish),
[BuzzASR/turkish](https://huggingface.co/BuzzASR/turkish)) and give up English.

Two things were tried to make Whisper answer sooner, and one was kept.

* *Sizing the audio context to the utterance* (the encoder is most of the
  cost, and it always reads 30 s). Twice as fast and useless: 43 % of words
  wrong at utterance length, 25 % with two seconds of padding, 11-15 % with
  eight. **Rejected.**
* *One encoder pass.* The language is chosen between the call's two languages
  from the same features the text is decoded from, instead of a detection pass
  and then a transcription pass. **Kept.**

The recogniser is told what to expect: one sentence, in the caller's language,
naming the projects and chats on the computer. An utterance under a second and
a half stays in the call's language: allowed to choose, Whisper heard the
Turkish for "okay" as "come on" in six noisy clips out of nine.

### End of turn: Silero VAD, Smart Turn, and a hold before the answer

Silero VAD v5 (MIT) on 32 ms windows says where speech is. Recognition starts
after 64 ms of silence, speculatively: if the caller goes on, it is thrown
away. [Smart Turn v3.2](https://huggingface.co/pipecat-ai/smart-turn-v3)
(BSD-2, 23 languages including Turkish) reads the last eight seconds of audio
and says whether the sentence sounded finished: 23 ms on two CPU threads here,
and it called 98-100 % of finished Turkish sentences finished. When it does,
and the transcript does not end on words that promise more (the `trailing`
list of the language pack; an entry may be several words, and the sentence
must end on all of them), the turn is committed after 288 ms of silence;
otherwise after a second, however sure the model is. LiveKit's turn detector
was not used: its licence ties it to LiveKit Agents.

Its other half, holding on when the speaker is not done, does not hold up in
conversation. In the call of 5 December (5c364f8a857e) the owner spoke Turkish
in long thoughts with short pauses, and all eight turns were committed after
320-384 ms of silence with `turn_p` 0.96-0.98: nearly every clause end
sounded finished, the long wait was never taken, and he was answered in the
middle of what he was saying.

So the commit is only where the work starts, not where the answer is heard.
The turn is still committed at 288 ms (recognition at 64 ms, and the daemon
puts the words to Claude at once), but no sound of the answer leaves for the
phone before the caller has been silent for the **hold** (`hold.py`, 900 ms to begin with). An answer
that is ready sooner waits; Claude's first clause usually is not (below), so
the hold costs little. If the caller speaks again inside the hold (64 ms of
speech, as in a pause before the commit), the answer is dropped unheard
(nothing was played, so there is no barge-in and no flush), and the turn goes
on: the engine hears the earlier words and the new ones as one clip, and the
daemon answers that one turn. The half answered first is taken out of
Claude's conversation (`talker.py` rewinds the CLI's conversation to before
its message), so the model sees one message for the turn, not the fragment
and then the whole; the STATE and NOTE lines the removed message carried go
in the new one. An action the model writes for a turn waits until the hold
says the turn stands, so nothing is done for words the caller went on from.

**A long turn** is not answered in its middle. The recogniser takes 28 s at
once; a caller still speaking then is cut at the quietest place of the last
four seconds, that part is recognised while they go on, and the whole turn is
answered when it ends (`Line._part`). If a part could not be recognised, the
caller is asked to say it again rather than answered on half of it. When a
turn began over the call's own voice, whole sentences of that voice at the
head of what was heard are taken off (`_past_echo`): a greeting caught by the
microphone was once read as the caller's.

The hold is the caller's own. A cut-off, speech that resumes inside the hold
or a barge-in within 1.5 s of the first sound of an answer to an utterance of
2.5 s or less, adds 200 ms to it for the rest of the call, up to 1.6 s. The
daemon keeps it in `<home>/talk/hold.json` for the owner's next call, and a
call without a cut-off lets it down by 50 ms, never below 900 ms.

### Answering: Claude, one warm process per call

The call used to be answered by a small local model (Gemma 4 E4B), and it was
fast and not much use: asked "what's up?" it listed the chats, asked why it
kept doing that it listed them again, and asked to sum each one up it read
out a quoted fragment and stopped. The owner's decision (4 December 2026):
the call is answered by Claude through the subscription `claude` CLI, and
the speed is to be won back around it.

So each call starts its own `claude` when it opens (`talker.py`): the
computer's own Claude sign-in, nothing loaded (no settings, hooks, tools, MCP
servers or CLAUDE.md, no thinking), the rules in `phrases.py` as its system
prompt, and stream-json both ways for the whole call. The conversation is the
process's own, so a turn sends only what is new: the caller's words, what the
computer did since (a NOTE: "the approve was done"), and the state of the
computer only when it changed. The prompt cache stays warm, and the process
is asked one throwaway question while the greeting plays, so the caller's
first words do not wait for a program to start (1.3 s) or a cache to be
written. The answer is streamed to the engine as it is written; its first
clause is voiced at once (below). An answer still being written when the
caller says something new is interrupted. One that has not come in 10 s is
given up on, in words, and waited out or the process stopped, so that it is
never taken for the answer to the next question (the first question, asked
while the program starts, waits up to 45 s); a process that dies is started
again by the next turn, at most once a minute, and a plan's usage limit is
said as such.

Measured in exactly that form, 23 turns in Turkish and English against a
made-up computer (small talk, the call's failures above, a fact, a hand-off,
"is it done?", the chat's answer arriving, a follow-up, approve, stop, bye):

| Answering model | first words | first clause (what the voice waits for) | right |
|---|---|---|---|
| **Claude Sonnet**, warm process | **522 ms** median, p90 1043 | **687 ms** | 23/23 |
| Claude Haiku, warm process | 684 ms, p90 784 | 815 ms | 19/23: tells the chats as small talk, takes Whisper's "thanks for watching" for a goodbye |
| Claude Haiku, a warm session of the older kind (2 Dec) | 842-2467 ms, median 1395 | | |

The rule given was Haiku unless Sonnet came within about 300 ms of it.
Sonnet came first, by 160 ms, and made none of the mistakes, so it is Sonnet
(`DIVAN_TALK_MODEL` names another). Each turn is a request on the owner's
plan; a cached turn is small, and it is the background chats that do the
expensive work.

What it costs, plainly: the local models answered sooner. Before the owner's
decision, with the same prompt and a corrected cache (a bug in it, gone with
the code, had the hybrid model forget nothing between turns), on 40 harder
turns: Qwen3.5 9B 4-bit gave its first clause in 289 ms and got 36 right,
Gemma 4 12B 4-bit 37 right (639 ms, while an image model shared the GPU),
Gemma 4 E4B 202 ms. A local model is about 0.4 s faster to the first word and
is not what the owner asked for: in whole calls the 9B one still answered
"okay, let's cancel it" in words instead of cancelling, and offered to start
research instead of starting it. The 26B and 35B
mixture-of-experts models (15-20 GB at 4 bits) were not tried: with the
engine's other models they would need more memory than this shared computer
has free. Local weights for answering are no longer downloaded or loaded; the
engine holds about 4.3 GB in a call, not 7.

**What Claude is not trusted with** is in "Nothing by accident" below: it
proposes; the daemon decides what is done.

### Speech: Yazgi for Turkish, Kokoro for English

| Voice | licence | first audio | speed | naturalness (authors' UTMOS, Freya-TR-Eval) | understood back by Whisper |
|---|---|---|---|---|---|
| **Yazgi-TTS-1**, 81 M, 8 voices, CPU | Apache-2.0 | **97 ms** as streamed here (388 as shipped) | 3.7× real time on 2 threads | 4.01 | 2.9 % WER |
| Okur v1.0, 9.8 M, one voice, CPU | Apache-2.0, weights CC BY 4.0 | 72 ms for a whole sentence | 28× | 2.93 | 2.9 % WER |
| **Kokoro-82M** (English), MLX | Apache-2.0 | 60-130 ms | | | |
| macOS `say` | system | 850-1060 ms | | | |

[Yazgi](https://huggingface.co/erkamk/yazgi-tts-1) is much the more natural
of the two Turkish voices and both are understood equally well.
[Okur](https://huggingface.co/ahakan/okur-tts) would be faster still and
needs Python 3.13, which the daemon does not run on. Yazgi is streamed in
steps of our own: its library yields first audio after six codec frames and
four of lookahead; one frame and two of lookahead gives 97 ms and is closer to
the unstreamed audio (38 dB against 20), and the chunks after it grow only as
fast as the audio already sent buys time for, so the phone's buffer never
empties (the library's own schedule left 170 ms of silence mid-sentence).

Not usable: XTTS-v2 and Fish (non-commercial licences), Kokoro, Qwen3-TTS,
Pocket TTS, Voxtral TTS (no Turkish), Chatterbox multilingual and FreyaTTS
(several times the size for a voice not measured here).

A first clause is spoken as soon as it exists; one that runs past six words
with no comma is started on its first five (`DIVAN_TALK_EARLY_WORDS`, 0 to
switch off). That is about a hundred milliseconds on long answers, and a seam
in the sentence that has to be judged by ear.

### Speech to speech: none

Moshi and Unmute speak English and French; no open full-duplex model speaks
Turkish, and the hosted ones (OpenAI Realtime, Gemini Live) are paid and take
the audio off the computer. **Rejected.**

### Echo and interruption

The phone runs Apple's voice processing (`setVoiceProcessingEnabled`) on the
input node, in `voiceChat` mode: the canceller needs to be on before the
engine starts, and converges in a few hundred milliseconds
([Apple forum thread](https://developer.apple.com/forums/thread/829784),
[WWDC19 510](https://developer.apple.com/videos/play/wwdc2019/510)). The
computer does not rely on it alone:

* speech over an answer must last 250 ms before anything happens, and then the
  answer is *held*, not thrown away; if what was heard turns out not to be
  speech for the computer, it plays on from where it stopped;
* what is heard over an answer and is mostly the answer's own words is the
  echo, and is dropped.

## Where the time goes

From the caller's last word, in a call on this machine with the GPU free
(medians of the turn log, 4 December, with the hold added; the phone's own
measurement is the last line):

| at | what |
|---|---|
| 0 ms | last speech window |
| 64 ms | two silent windows: recognition starts; the end-of-turn model runs beside it (23 ms) |
| ~390 ms | the words are known (Whisper, about 330 ms); a finished sentence is committed (288 ms of silence have passed), and the daemon asks Claude |
| 900 ms | the hold: no answer is heard before this much silence (more for a caller who was cut off, up to 1.6 s); speech before it drops the answer and the turn goes on |
| ~960 ms | Claude's first words (median 573 ms, 401 to 1254, over 26 turns) |
| ~1110 ms | the first clause is complete, and goes to the voice |
| ~1230 ms | first audio leaves the engine (Yazgi, about 120 ms), or at the end of the hold if that is later |
| + one round trip | the network, there and back |
| + 40 ms | the phone's playout buffer |

A sentence the end-of-turn model thinks unfinished, or that ends on a
trailing word, waits a second of silence instead of 288 ms before it is
committed, and that second is added. Claude could be asked on the words
before the commit; it was not done, because for a finished sentence the words
arrive after the commit point anyway.

What the hold costs, measured on the turn logs of the four calls kept before
it (22 turns): first audio left the engine 742 to 2974 ms after the last word,
median 1172 ms. A 900 ms hold would have delayed 6 of the 22, by a median of
124 ms (29 ms over all turns), and none of the eight in the call that showed
the problem. Each turn's log line now says what it cost (`held_ms`).

### What was measured

With `talk_phone.py` (the phone's protocol, buffer and clock, fed recordings
of a synthetic Turkish caller), against a throwaway daemon, the models warm.
"ms" is what the phone reports: the caller's last word to the first sound at
the speaker.

| Condition | answers | median | p90 | worst | gaps heard |
|---|---|---|---|---|---|
| loopback, one caller, GPU free (two runs) | 18 | **1321 ms** | 1829 | 2279 | none |
| loopback, every scenario, with another job on the GPU during three of them | 25 | 1762 ms | 3831 | 6288 | 30 ms |
| 110 ms round trip, ±15 ms jitter, 1 % loss, GPU free | 4 | 1507 ms | | 2088 | none |
| three callers speaking at once | 9 | 1943 ms | | 2751 | 12 s in all |
| the owner's call of 4 December, before this (local model, an image model rendering on the same GPU) | 5 | 3767 ms | 4607 | 4607 | 16 s in all |
| loopback, one caller, before this (local model, GPU free) | 30 | 841 ms | 856 | 884 | none |

Read plainly:

* **Claude costs about half a second, and the target of 1.2 s was missed.**
  One caller on loopback hears the first words about 1.3 s after their own,
  where the small local model took 0.85 s; on a 110 ms line, about 1.5 s.
  The half second is Claude's first words (0.57 s median, warm process and
  cache) against a local model's 0.12 s; nothing around it got slower.
* **Under load it is now better, not worse.** The owner's call of 4
  December was slow because an image model (FLUX, via mflux, for another
  job) was rendering on the same GPU through all of it: Whisper took 0.7 to
  1.4 s instead of 0.33, the local model's answer stalled, the phone ran dry
  mid-sentence, and when the caller said "and?" into the silence the rest of
  the answer was dropped. The missing `llm_*` numbers of that call were the
  log's fault: they were written only with an answer's first sound, and a
  slow answer finished after it (fixed). With Claude answering, only the
  recogniser and the voices share the GPU: in the runs where the image job
  rendered, Whisper took 1.4 to 3.4 s and Claude's first words still came in
  0.5 to 0.6 s.
* **Three callers at once** cost each other about 0.6 s, and long answers
  are heard with gaps: two Turkish voices serve all calls, and an answer
  spoken a clause at a time can wait for a voice between its clauses.
* **A bad line is heard as late, and at 5 % loss also as gaps**, as measured
  with the previous model (three quarters of a second of silence over twenty
  utterances at 240 ms and 5 % loss): this is the cost of TCP that WebRTC
  would not have paid, and the answering model does not change it.
* Hanging up and calling again: the line is open 13 to 24 ms after dialling
  and the greeting's first sound is at 101 to 142 ms, as long as the engine
  is still up (fifteen minutes); a cold engine takes about eight seconds, and
  the phone says so. Claude starts beside the greeting (about 1.3 s) and has
  been asked once before the caller's first words are.
* A socket dropped mid-call is taken up again by the same call, with what
  was said so far and anything pending.

Recognition through the whole call (Opus, the daemon, voice activity, the
end of turn, the hint, Whisper), 40 FLEURS utterances each: 11.4 % of words wrong in the
phone condition and 17.0 % in the noisy one, against 9.8 % and 14.6 % for the
recogniser alone on the full sets; three of forty utterances were split in two
by a pause, and one lost a part to the noise checks.


## Calls in the web panel

The web panel is a call client too, beside the phone (`web/src/lib/call.ts`
for the audio and the wire, `web/src/components/Call.tsx` for the button and
the window). It speaks the protocol of docs/PROTOCOL.md ("The call") by the
same rules as the phone; what differs is what a browser has.

**Where a call is placed.** A chat's head has a Call button about that chat
(`kind: "chat"`, its `chat_id`), dialled to the chat's own computer: not to
the computer that hears its dictation (`listener()`), which may be another
one. The Machine header has a general call button for the focused computer (`kind: "general"`).
A button is drawn only where that computer is connected and its
`host.status` says `talk: true`; none where it says `false` or nothing. The
panel holds one call at a time, and every other call button waits while it is
on. A computer the panel reaches through another one is called through
`/peer/<id>/talk` there, under the rule of `/peer/<id>/ws` (docs/PROTOCOL.md,
"the gateway"). The `hello` carries the dictation language from Settings
(`tr`, `en`, ...; `en` for one Whisper does not know) and offers only
`pcm16`.

**The window** stands in the corner over every page rather than being a page
of its own: what the call is doing (connecting, listening, hearing you,
thinking, speaking, reconnecting, ended), the last six lines said on both
sides as they come, and the median of its first-sound numbers once there are
any. What the computer proposes and waits for a yes to (`pending`) is shown
in full, the whole command or file, with yes and no as buttons that send
`confirm` with that proposal's id; `verb: null` takes it away. An approval
that cannot be answered by voice (`open`) takes the panel to that chat, with
its approval up, and the call goes on beside it. Mute stops the frames; hang
up sends the panel's numbers (`stats`) and `bye`. A page that is closed hangs
up too, rather than leave the computer waiting for a socket that is not
coming back. The start sound plays once the microphone is open, as the call
is dialled, and the stop sound when it ends: the files dictation uses.

**The microphone** is `getUserMedia` with the browser's echo canceller, noise
suppression and gain control on. It and the speaker are one `AudioContext`,
so they run on one clock: a small AudioWorklet hands every block of the
microphone over with its frame number, which, less the track's input latency,
is the capture clock `t_ms` counts from. The sound is taken down to 16 kHz
and sent as 20 ms `pcm16` frames, numbered from 1, continuously while the
call is open and not muted. Nothing is kept from before `ready`: the call
starts with the computer's greeting, not with the caller's words.

**The answer** comes as 24 kHz `pcm16` frames, kept by utterance and played
through Web Audio, scheduled a little ahead of the speaker in 20 ms pieces so
that when each sample sounds is known. An utterance starts once 40 ms of it
are here or `utt_end` has come. `hold` takes back what was scheduled and not
yet heard and keeps it; `resume` plays on from the same sample; `flush` drops
everything buffered up to and including the utterance it names, and frames
that still come for those are dropped too. `first` goes once an utterance's
first sample is at the speaker, with `ms` from its `eos_t` and the moment
itself on the capture clock (`t_ms`); `played` once its last one was, with
`t_ms` the end of that sample plus the output latency, which is what a
spoken yes is judged against. A flushed utterance, or one the computer
ended as cut, is never reported played.

**A lost socket** (closed without `bye`) is dialled again with `resume`
while the microphone stays open, sooner at first and then every 1.5 s, for
22 s (12 s for a call that never opened); then the call says it was lost.
A `4401` ends it at once: the browser is no longer paired.

Not done here: Opus from a browser (the daemon always speaks `pcm16`: 256
kbit/s up and 384 down, which a tailnet or a tunnel carries); calls
through one gateway count as that gateway's one device to the peer, so the
third at once is refused (`4429`); and the browser's echo canceller has not
been heard against a laptop's own speakers. The computer does not rely on it
alone ("Echo and interruption").

`web/scripts/test-call.mjs` drives the buttons and the window against a
stand-in `/talk` in the page, with a fake microphone and a speaker that
records what it is given: the `hello`, the frames and their clock, the
buffer, `hold`, `resume` and `flush` to the sample, `first` and `played`,
the pending yes and no, `open`, hanging up and coming back.
`daemon/tests/test_panel_dictation.py` holds the relay.
`web/scripts/e2e-call-browser.mjs` times a real call (below).

### A call from the panel, measured

7 December 2026, this computer, a throwaway daemon on loopback (its own
`DIVAN_HOME`, `talk = true`) on the computer's shared engine, warm, with
Claude answering on the signed-in subscription; the panel built from this
tree and opened in headless Chrome 158 by `web/scripts/e2e-call-browser.mjs`.
The load average was 10 to 17 from other jobs, with no image model on the
GPU. The script gives the page a microphone before the panel's code runs, as
the dictation's script does (a headless Chrome here has no audio device), and
a speaker that keeps each piece the panel schedules (when, how long, how
loud) instead of sounding it, so "first sound" is when the first piece of an
answer was set to start, plus 20 ms of output latency. The caller is three
Turkish recordings made with macOS `say`, each given once the last answer
was played out: "how are you" (1.6 s), "what is happening on this computer
now" (2.5 s) and "all right, thank you, bye" (2.8 s).

| | measured |
|---|---|
| the `hello` | `kind: "general"`, `lang: "tr"`, `codecs: ["pcm16"]`, from the Machines page |
| press to `ready` | 409 ms |
| press to the greeting's first sound | 722 ms |
| frames up | 1615, `pcm16`, 20 ms, numbered from 1 with no gap, `t_ms` 20 apart |
| frames down | 915, every one scheduled to the speaker |
| last word to first sound | **1621 ms and 1539 ms**, the two answers |
| the panel's own `first` (from `eos_t`, as the phone counts) | 1573 and 1422 ms; the engine's first audio out (`out_ms`, from the same `eos_t`) was 1513 and 1370 ms, so the socket, the panel's 40 ms buffer and the output latency added 52-60 ms |
| where the rest went | recognition 374 and 351 ms, Claude's first words 666 and 618 ms, the voice's first audio 197 and 117 ms, no hold waited |
| the words | all three heard right, and answered to the point (it is well; the computer is quiet, no chat open, nothing waiting for approval) |
| the end | the goodbye was answered with a goodbye, the panel reported it played, and the computer ended the call (`bye`); the panel did not dial again |

The phone's script measured a median of 1321 ms over 18 answers on loopback
with the GPU free (above, "What was measured"), counted from `eos_t` as the
panel's own `first` is, with Claude's first words at a median of 573 ms. The
panel's 1422 and 1573 ms are two answers, too few for a median, on a busier
computer with Claude's first words at 618 and 666 ms; what the panel itself
adds after the engine is the 52-60 ms above.

## Nothing by accident

Noise, half a word and a misheard phrase must not send, start, stop or allow
anything. The guarantee is in code that no model can talk its way past
(`daemon/divan/talk/policy.py`, `tests/test_talk_policy.py`). Claude only
writes a line; the daemon decides what, if anything, is done. There are two
kinds of action, guarded differently.

**Work handed to a chat goes at once.** Sending a chat a message and starting
a new one are what the call is for, and a conversation that stops for a
read-back and a yes every time is not a conversation. So they are not read
back; instead:

1. **Only a sentence starts work.** What was heard must be three words or
   more, heard with the confidence a yes needs (`hand_off_refusal`); one word
   is enough when it answers what the call has just asked. A word or two out
   of nowhere, a mumble, and the phrases the recogniser writes over silence
   (the pack's list, dropped before any model sees them) start nothing.
2. **What is sent carries what was said, whole** (`phrases.handed`). A word
   the model's tidier version leaves out can turn the meaning round ("tell it
   not to push to main" is "Push to main." without its "not"). So when the
   caller's first sentence holds the whole instruction, it is sent as it was
   said. After that the model's version goes with everything the caller has
   said in the call under it, what an earlier sentence forbade included, and
   the chat is told that those words count where the two differ. When fewer
   than a quarter of its words were spoken in the call at all, it is the model's own,
   as after "go for it" to something it offered, and nothing is sent.
   Until 28 December 2026 only the last sentence was looked at: in a call that
   asked for four chats all four were refused, and the model, not told, said
   they were open. Whatever is not handed off is now said, and the model gets
   a `NOTE` of it: only a `NOTE` lets it say that work was started.
3. **The call says what it did**, in fixed words, once it is done ("I've
   handed that to a new chat in alpha. I'll tell you when it's back."), and the
   caller can call it back: a chat this call handed work to is stopped by voice
   ("cancel that") without a read-back, on the same bar as a hand-off; a word
   or two ("stop it") or a mumble is read back first. A bare "cancel" or
   "stop" stops nothing: it is what people say to a voice that is talking.
4. **Nothing said unasked acts.** When a chat answers, the model is told
   (`EVENT`) and says what it found; whatever it writes back to that, nobody
   asked for it, and nothing is done. What it found is told until it has been
   heard: if the caller speaks first, or over it before a word of it, it is
   told again at the next pause.

What this does not do: a sentence that is whole as far as the recogniser can
tell and still half an instruction ("tell the demo chat", and then a pause)
passes the first check; what stands between it and a chat is the model, which
asks what to tell it. It did, in every scripted call; a smaller local model
did not. And a misheard sentence of three confident words that reads like an
instruction is sent: the call says so at once, and "cancel that" stops it.

**Everything else is read back and needs a yes**: allowing or denying an
approval, and stopping a chat this call did not hand work to.

1. **A voice only proposes.** The model can write `DO approve c1`; the daemon
   does not carry it out. It reads it back, word for word as it would be done,
   and shows it on the phone with a yes and a no button.
2. **Only a clear yes carries it out.** The next thing heard must be, whole, a
   phrase from the yes list; the recogniser must be confident of it; it must
   have 220 ms of speech in it; and the phone must have reported the read-back
   as played to its end. A yes spoken over the read-back is asked for again.
   While a proposal waits, what is said is heard without the names hint:
   with a hint ending in a clipped chat title the same spoken Turkish yes
   scored -1.02 against -0.21 without, -0.8 is the bar, and with long titles
   in the hint the yes was written as another word.
   Anything else drops the proposal, and what was said is answered afresh.
3. **A proposal lapses** after 25 s. A yes later than that is a yes to nothing.
4. **Before that**, an utterance is not taken as speech at all when the
   recogniser says it probably is not, is unsure of its words, or wrote one of
   the phrases it is known to write over silence (the pack's list).
5. **The call is not ended by a guess**: `DO bye` needs a farewell in what was
   heard.

Measured on 200 short clips (four voices, clean and with noise at 12 and 5 dB,
through Opus): of 84 spoken yes phrases 66 were heard as one and 65 passed the
gate; of 48 spoken no phrases and 12 bursts of noise, **none** passed.

What this does not do, said plainly: it cannot tell half a yes from a whole
one. A recogniser completes a word that was cut short, so of 56 yes phrases
cut off part-way, 14 to 16 were written out whole and passed, in one-word and
two-word forms alike; asking for a longer phrase would not have helped.
The names hint does not change this: with it, without it, or with any shape
of it, a clip cut after "Eve" scored as high as the whole word, so the
whole-call run has no half-yes scenario to pass or fail. A
proposal is therefore safe from noise, from other words and from a no, and is
carried out by a yes that was begun and not finished. Two consequences were
drawn. The yes list of a language must not hold a bare imperative whose
negative is the same word with a suffix (in Turkish, "send" and "do not send"
differ only by their ending, and the one clip of a no that was *written* as a
yes was exactly that; the confidence check refused it). And the phone shows
every proposal with a yes and a no button, which are not subject to any of
this.

**Dangerous approvals are never answered by voice.** The server's permission
code decides what is dangerous (`security.destructive_reason`: it spends
money, exposes the machine or a secret, can destroy data). What it found is
carried on the approval itself (`hazard`), judged where the permission hook
judges it, in the folder the shell stands in, and before the machine's
`ask_for` is applied: a computer set to be asked only about money still does
not get `rm -rf build` approved by voice from a shell that has moved to the
home folder. An approval without that finding is judged again in the shell's
folder if it names one, and refused if it does not. A voice may answer only
when there is no danger, no reason and no hazard, the request is not a form,
and the tool is on a short list.

**What is approved is heard and shown in full, or it is not approved by
voice.** A command is read out whole (up to 200 characters; a longer one goes
to the app). A file is named with its folders inside the chat's project; a
file outside the project (`~/.ssh/authorized_keys`, `~/.zshrc`) is not
something a voice approves. The same words are on the phone's card, so a tap
is a tap on what was read.

**A read-back that was cut was not heard.** The phone reports an utterance as
played when it finishes it; one the caller spoke over is known to the daemon
as cut, its report is ignored, and it is read out again before a yes counts.
A tap names the proposal it was made on, and one that arrives for another is
ignored. A call whose phone is revoked is closed with the phone's other
sockets, and pairing is asked again at the moment anything is carried out.

Otherwise the caller is told it must be answered in the app, and the phone is
sent there. All of it is checked again at the moment of the yes, against what
is waiting then.

## What each call writes down

The phone logs, for every answer, the milliseconds from the caller's last word
to the first sound at the speaker (`[talk] answer N: … ms`), shows the median
on the call screen, and sends each number to the daemon. The daemon writes one
line per call to `<home>/logs/talk.jsonl`: both ends' medians, every turn's
stages (`stt_ms`, `turn_p`, `silence_ms`, `llm_first_ms`, `llm_ms`,
`tts_first_ms`, `out_ms`, `phone_ms`), the hold the turn was given
(`hold_ms`), how long its answer waited for it (`held_ms`) and how many
earlier parts it took in (`merged`, 0 for a turn the caller did not go on
from), what was dropped and why, interruptions, merges and cut-offs, the hold
at the call's start and end (`hold_ms_start`, `hold_ms`), reconnects, and the
phone's own count of milliseconds it ran dry. The same
summary is one line in `daemon.log`. No audio is kept, and no transcript
either unless `talk_transcript = true` is in config.toml: then the line also
carries `said`, every caption both sides saw, with its second into the call and
why a phrase was dropped, for reading back a call that went wrong.

## Testing it

`daemon/scripts/talk_phone.py` is a phone made of recordings: it speaks the
protocol as the app does, plays what comes back through the same 40 ms buffer
in simulated time, and so measures what a phone measures. `talk_calls.py`
drives whole calls with it against a throwaway daemon and reads the daemon's
database for what was actually done. `talk_line.py` puts a lossy mobile path in
between. The calls include small talk, a summary of every chat, work handed
off with the conversation going on, the chat's approval and then its answer
arriving mid-call and being told, a question about what it found, "cancel
that", a half sentence, words not meant for the computer, the recogniser's
silence phrases and noise, and a stop and an approval that need their yes.
`tests/test_talk_policy.py` holds the guarantees above with no model at all,
and `tests/test_talk_review.py` how an answer is streamed and dropped.

## Running it

Calls are off until somebody turns them on, and can run only on Apple silicon
(or anywhere with unix sockets, against an engine somebody else runs). A
daemon that cannot hold a call says so in `host.status` and the apps draw no
button. Two steps, both deliberate:

```bash
brew install opus                  # the codec; without it calls are held in PCM
divan talk-engine --fetch          # the models: about 3 GB, into this user's Hugging Face cache
```

```toml
talk = true                        # in config.toml
```

`--fetch` is the only thing that downloads. An engine the daemon starts runs
offline: where the models are missing it says so, the caller is told to run
the line above, and nothing is fetched behind anybody's back. `voice = false`
(no speech recognition at all) switches calls off too, and so does a
`voice_call = false` left over from the old call.

The answers come from Claude Code, signed in on the computer: the sign-in
the daemon's chats use by default. With that, the first call starts an engine
on a socket in the daemon's home (about 4.3 GB of memory while it is up), a
call after that opens at once, and the engine leaves fifteen minutes after
the last call. Each call also runs one `claude` of its own while it lasts. `talk_voice_tr` is one
of Yazgi's eight voices (`female-01` … `female-04`, `male-01` … `male-04`),
`talk_voice_en` one of Kokoro's.

English words that are not in Kokoro's dictionary (an unusual project name)
are left out of what is said: pronouncing them needs espeak-ng, which is
GPL-3.0 and so is not installed by this project. `pip install
"divan[talk-espeak]"` adds it for whoever chooses to.

### One engine for a whole computer

Where several people run daemons on one machine, each engine of their own
would hold four gigabytes. One engine for all of them:

```bash
DIVAN_TALK_SOCKET_MODE=660 divan talk-engine --socket /Users/Shared/divan/talk.sock
```

run by one user under launchd (`KeepAlive`, `ProcessType` `Interactive`), with
the socket's group one the daemons' users share, and in each person's
`config.toml`:

```toml
talk_engine = "/Users/Shared/divan/talk.sock"
```

Naming the engine is enough to turn calls on, with no `talk` line. A
`talk = false` line still keeps them off (older daemons wrote one into every
file): set it to `true`, or take it out.

A daemon uses that socket only if it could not have been put there by just
anybody: the socket and its folder must belong to this user, root or an
administrator, and neither may be writable by everybody. (`/Users/Shared`
itself is; a folder inside it that is not, is fine.)

The engine reads no language pack and no daemon state: each call brings its
own word lists. It answers nothing: each daemon asks Claude on its own
owner's sign-in and sends the engine what to say. It hears every caller's audio, so it
belongs to somebody all of them trust. `DIVAN_TALK_VOICES` (default 2) is how
many callers can be spoken to at the same instant in Turkish; a third waits
for a free voice.

A daemon and an engine can be of different versions of the code (the daemon
updates itself; a shared engine is restarted by whoever runs it). The engine
says so, the daemon logs it and calls anyway, as long as the two speak the
same protocol (`wire.ENGINE`) and the engine's ready handshake lists
`confirmation-timeline-v1`: a call on mismatched code beats none. Of
different protocols they refuse each other, and the caller is told: an
engine of the first protocol answers with a model of its own, which a daemon
of this one never hears, and the other way round nothing would be said at
all. An engine without the capability is refused with an update/restart
error before any voice is sent, rather than silently ignoring confirmation
answers. Nothing a client sends stops an engine.
The one engine a daemon does replace is its own: the one it started, known by
the pid it wrote beside the socket in its own home, and only when no call is
on it.

## Dictation

The chat screen's microphone on the phone dictates into the text box through
the same path a call uses (`daemon/divan/talk/dictation.py`; the wire is
"Dictation" in `docs/PROTOCOL.md`). A tap plays the start sound and opens the
microphone; words appear in the box while the person speaks; a second tap
plays the stop sound, and the last phrase's final words land a moment later.
Holding the microphone still records a voice note. The web panel's
microphone does the same wherever the computer that hears it has calls on
("In the web panel", below).

It used to record the whole thing as an m4a, upload it when the person
stopped, and wait for the daemon's whisper: nothing was in the box while they
spoke, and the text arrived after the upload and a recognition of the whole
recording.

**What the engine does.** The phone streams the call's 20 ms Opus frames; the
engine runs the call's Silero VAD over them and the call's Whisper
large-v3-turbo, and nothing else: no turn model, no Claude, no voice. While a
phrase is spoken it is recognised as it stands every half second of new
speech, and that is sent as a preview. After 64 ms of silence the phrase so far
is recognised again; if the silence reaches 384 ms that recognition *is* the
phrase's final text, so the words land about a recognition after the pause
began rather than after the pause and then a recognition. Finals go out in the
order spoken, each recognised with the finals before it as Whisper's prompt
(with the project names, the chat's title and a few words of the trade), so a
sentence cut at a pause keeps its topic and spelling. `end` closes the phrase
being spoken at once.

**Accuracy is the call's.** Every word that becomes final is Whisper
large-v3-turbo with its full 30 s context, the model the table above chose.
The previews are the same model on less audio: a smaller, faster model would
have been allowed for them, and was not needed, since the large one keeps up
at one preview per half second (about 0.3 s of GPU each, below a call's
hearing in the GPU queue).

**What the box shows** (`app/src/dictation.ts`): the finals in order after
whatever was typed before the tap, then the preview of the phrase still being
spoken, revealed a word at a time. A final word, once shown, is never
rewritten; only the trailing preview changes, and a word in it that the next
preview worded differently changes where it stands, with nothing after it
typed out again. Whisper writes the same phrase with a capital or a comma one
half second and without it the next, and going back to the first difference
retyped whole sentences. `app/scripts/test-dictation.cjs` holds that over 2000
generated dictations.

**What is not shown**: a guess Whisper was unsure of at every temperature is
its likeliest, not its last, and a word in a script the dictation's language
is not written in (`own_script` in `talk/models.py`: Chinese in Turkish, as
seen on 7 December 2026) is dropped, on `POST /dictate` too.

**A line that breaks loses nothing.** Phone and panel keep every frame until a
final phrase covers it. When the socket closes, or stops carrying anything for
eight seconds without closing, they dial again and send what is kept, and the
words go on where they were (docs/PROTOCOL.md, "Dictation";
`DictationKeep.swift`, `Line` in `web/src/lib/talk.ts`). After the stop tap
the last words are waited for until thirty seconds have brought none; a text
whose end is missing is then said to be short. On 28 December 2026 a line
stalled under a fifty-second dictation: the app threw the audio away and left
the preview in the box as if it were all of it.

**Leaving the app** (`app/src/use-dictation.ts`): a dictation that is up ends
the moment the app is not in front, with what it heard kept, so no microphone
is left open in a pocket. A start that is still opening is given up only when
the app goes to the background: iOS asks for the microphone inside the start,
and asking makes the app inactive, not backgrounded, so a first dictation has
to survive the question. The box is locked while it dictates; text the screen
puts there itself before a word is shown (a message taken back from the
outbox) stays, and the words go after it. `app/scripts/test-dictation-screen.cjs`
covers each case.

**The sounds** are Claude Desktop's own dictation cues (start:
`enter_voice_mode.mp3`, stop: `exit_voice_mode.mp3`, in `app/assets/sounds/`),
played through the line's own audio graph, so the echo canceller removes them
from what the microphone hears. The start sound plays the moment the
microphone is open, before the socket is; frames heard before the computer
says `ready` are kept and sent then. Their player is part of the line's
graph from the start; when the graph is rebuilt under a playing sound (voice
processing changes the route about 80 ms after the microphone opens, on the
simulator at least), the rest of the sound plays from where it was cut. Each
sound logs when it began and when it had played out (`cue start played: …`
under the `dev.divan.talk` subsystem).

**Kept warm.** A dictation must not wait for a model to load (9.6 s and
15.9 s, measured below), so where calls are on the daemon starts its own
engine when it starts, keeps it for as long as it runs (`--idle-exit 0`),
checks it once a minute and starts it again if it died, and replaces one left
from other code when nobody is on it. `talk_resident = false` in config.toml
goes back to an engine started on the first call or dictation that leaves
after fifteen idle minutes. A shared engine (`talk_engine`) is its owner's to
keep up.

What it costs: the engine, idle and warm, had a resident set of **4.29 GB**
(4 286 000 KB and, after a restart, 4 299 808 KB, `ps -o rss`), the same
models a call holds: Whisper large-v3-turbo (about 1.6 GB of it), the two
Turkish voices, Kokoro, Silero and Smart Turn. A dictation adds no model.

### Measured

6 December 2026, this computer, a throwaway daemon on loopback with the engine
warm, the machine's load average between 7 and 16 (other jobs on the GPU and
CPU). The phrase: 9.9 s of Turkish, one sentence (a spoken request to fix the
payment page's bug, open a branch, run the tests and summarise), made with
macOS `say` and sent in real time as 20 ms Opus frames by
`daemon/scripts/dictate_phone.py`, which is the app's development `audioFile`
path without the phone. The old way was timed with the same script's
`--before`: the recording as an m4a, `POST /upload`, the daemon's whisper.

| | before (upload, then transcribe) | after (streamed) |
|---|---|---|
| tap to listening | the recorder starts on the phone; no words until the stop | dial to `ready` 27-64 ms (8 runs; the daemon's part 1-21 ms) |
| first words in the box | after the stop, all at once | 750-772 ms after the first speech (1515 ms on the first run after the engine started), then a new preview about every 0.5 s: 20 while the 9.9 s were spoken |
| last word to final text | 2284 ms for the first after a start, 692-733 ms after (3 runs), counted from the stop tap; on a phone add the m4a's finishing and the upload over the real network | 475-555 ms (8 runs, median 479 ms), on the phone's capture clock |
| the words | right but for "branch", written in a Turkish spelling | the same, "branch" in another Turkish spelling (the synthetic voice says it the Turkish way) |

Read plainly:

* The final text lands in about half a second after the last word, where the
  ticket that asked for this wanted under one; the old way's own best case,
  a warm model and an upload over loopback, is 0.7 s from the stop tap, and
  it showed nothing at all for the ten seconds before.
* "Tap to listening" on the computer's side is the socket: tens of
  milliseconds with the engine warm. The phone's own part, the audio
  session and the echo canceller starting, was not measured on a device
  here; the start sound plays as soon as it is done, before the socket is up.
* On the phone, the native part of it was then measured in the iOS
  simulator (below): the microphone open and the start sound playing in
  under 200 ms of the tap.
* Without the resident engine the first dictation after a quiet quarter of
  an hour would wait for the models: 9.6 s and 15.9 s in the two starts
  measured.

### Measured on the simulator

6 December 2026, a Debug build of the app on an iPhone 17 simulator
(iOS 27.2), paired with a throwaway daemon on loopback whose engine was warm,
the same 10.3 s Turkish phrase as `audioFile`. Nobody was at the simulator,
so the two taps came from the development route parameters
(`/chat/<id>?dictateFile=…&dictateTap=2500&dictateStopAfter=13000`, which call
what the mic's `onPress` and the stop button call); the app was paired by the
`-DivanPair` launch argument. Five runs, each a fresh install:

| | measured |
|---|---|
| tap to listening (the line's `listening` event) | 129-185 ms native, 163-213 ms in JavaScript |
| start sound begins | 139-194 ms after the tap |
| start sound played out (0.60 s file) | 668-675 ms after it began, the rest resumed after the graph rebuild |
| words in the box while speaking | yes (the picture taken mid-phrase shows the preview behind the stop button) |
| last word to final text | 412-700 ms (the engine's own count: 418-903 ms over all simulator runs) |
| stop sound played out (0.97 s file) | 975-1012 ms after the stop tap; the line ends `done` after it |

Two of the earlier runs, before the fixes this measurement led to, showed
what was wrong: the start sound was asked for while the engine had not yet
come up and was skipped, then was cut off 100 ms in by the graph rebuild; and
the computer closing the socket after `done` ended the line as `lost`, which
cut off the stop sound.

### In the web panel

The panel's microphone (`web/src/components/Mic.tsx`, beside every box that
has one) dictates over `/talk` too, where the computer that hears it reports
`talk: true` in `host.status`. Which computer hears is unchanged
(`listener()` in `web/src/lib/dictate.ts`: the chat's own if it is a Mac with
a transcriber, otherwise another of the person's Macs), and so are the
dictation language from Settings and the names Whisper is told to spell,
which the panel sends in the `hello` (`prompt`) because it sees the projects
of every computer it is paired with.

A tap opens the microphone and plays `enter_voice_mode.mp3` the moment it is
open; the socket is dialled beside it. The microphone is taken at 16 kHz mono
and sent as 20 ms `pcm16` frames (`web/src/lib/talk.ts`): a page has no Opus
encoder every browser shares, and the daemon takes both. What is heard before
`ready` is kept and sent once it comes, in order. The box
(`web/src/lib/dictation.ts`, by the rules of the phone's `app/src/dictation.ts`)
shows the preview of the phrase being spoken after whatever was typed,
revealed a word at a time; a final, once shown, becomes the box's own text and
is never rewritten, and only the trailing preview moves. The box is read-only
while the line is up, as on the phone. A second tap plays
`exit_voice_mode.mp3`, sends `end`, and the last final lands when `done`
comes. Esc gives the dictation up. The two sounds are the phone's files,
copied into `web/public/sounds/`.

Nothing else changes where `talk` is off, where the dictation language is not
one Whisper knows, or where the person chose the browser's own engine in
Settings: phrases go over `POST /dictate` as they end, or to the browser's
`SpeechRecognition`. A `/talk` that does not say `ready` within 5 s, or that
closes or errs first, is not a failed dictation: the same microphone, and
what it heard so far, go over `POST /dictate`. A computer the panel reaches
through another one is dictated to through `/peer/<id>/talk` there
(docs/PROTOCOL.md, "the gateway").

`web/scripts/test-dictate-talk.mjs` drives a chat's box and microphone
against a stand-in `/talk`: the start sound, the `hello`, the frames before
and after `ready`, the previews, the finals, the stop.
`daemon/tests/test_panel_dictation.py` holds the daemon's two additions (the
`prompt` and the relay). `web/scripts/e2e-dictate-browser.mjs` times the real
thing.

### Measured in the web panel

7 December 2026, this computer, a throwaway daemon on loopback (its own
`DIVAN_HOME`, `demo = true`) with the engine warm, the panel built from this
tree and opened in headless Chrome 158 by `web/scripts/e2e-dictate-browser.mjs`.
The phrase: 7.0 s of Turkish made with macOS `say` (the request to fix the
payment page's bug, open a branch, run the tests and write a short summary),
with 1 s of silence before it and 3.2 s after, 16 kHz mono. The two taps are
mouse presses on the new-chat composer's microphone button.

Chrome's own fake microphone (`--use-file-for-fake-audio-capture`) cannot be
used here: a headless Chrome started from a background session on this Mac
gets no audio device (`getUserMedia` waits on a permission nobody can give,
and an `AudioContext` never starts). So the script gives the page a
microphone before the panel's code runs, which hands the panel the
recording's samples 128 at a time at the pace they were spoken. Everything
after that is the panel's and the daemon's. The browser's own capture, a few
tens of milliseconds on a real microphone, is not in these numbers.

**With the GPU free** (no other job on it, load average 8-11), 8 dictations
one after the other:

| | measured |
|---|---|
| tap to the start sound | 1-3 ms |
| tap to `ready` | 43-142 ms (median 77), the daemon's part 0-2 ms; 2-6 frames heard before `ready`, all sent once it came, in order |
| frames | `pcm16`, 20 ms, numbered from 1 with no gap in all 8 |
| first words in the box | 802-1429 ms after the first word (median 807; the 1429 is the first dictation after a quiet half hour), then a preview about every half second: 13-14 while the 7 s were spoken |
| last word to the final's arrival | 593-754 ms (median 655). The engine's own count, from where its VAD put the end of speech (64 ms after the last loud frame), was 497-671 ms; the frames' and the words' way between the page and the engine is the other 19-32 ms |
| last word to the final in the box | **594-779 ms (median 687)**: the reveal added 1-51 ms, the previews having shown nearly all of it |
| stop tap to the stop sound | 0 ms (the same press) |
| stop tap to `done` | 2-69 ms |
| the words | right but for "open a branch" (below) |

The phone's script against the same daemon in the same minutes: first words
777-816 ms after the first word, 14 previews, the final 685-878 ms after the
last word. The panel's dictation is the phone's, a word at a time and under a
second from the last word to the final text in the box.

**With an image model on the GPU** (a FLUX batch held the GPU for an hour
before; load average 10-31). 12 dictations:

| | measured |
|---|---|
| tap to the start sound | 1-31 ms, under 10 ms in 9 of 12 |
| tap to `ready` | 54-368 ms, the daemon's part 1-95 ms; 2-18 frames heard before `ready`, all sent once it came, in order |
| frames | `pcm16`, 20 ms, numbered from 1 with no gap in all 12 |
| first words in the box | 2.3-6.9 s after the first word |
| last word to the final's arrival | 1.4-6.1 s in the 6 dictations whose final came; the engine's own count of the same was 1.3-6.0 s, so the socket and the panel added 83-108 ms |
| last word to the final in the box | 1.8-6.1 s: the reveal adds up to 0.4 s when the final brings words no preview had shown |
| stop tap to the stop sound | 0 ms (the same press) |
| stop tap to `done` | 17-67 ms where the final was in; 2.2-2.9 s where it was still being written |
| the words | right but for "open a branch", where "branch" and the Turkish verb after it came out as two other Turkish words. The panel's list of names is 870 characters here and its work words come last; Whisper is given the first 600, as over `POST /dictate`. The phone's script, with the computer's own shorter list, wrote "branch" right |

In the other 6 the engine had not finished the phrase 4 s after the stop,
and the panel gave up waiting as the phone does: the box kept the preview it
had shown. Both wait 30 s since 24 Dec 2026, when a Mac out of memory had
swapped the idle engine out: the first words after a pause took 6 to 13 s, no
preview had come either, and what was said was lost. The phone's own script (`dictate_phone.py`) against the same
daemon in the same minutes took 2.3-6.5 s from the last word to the final,
and 0.6 s once, so the time was the engine's, waiting for the GPU, and not
the panel's.

Three more were each tapped as the batch began its next image
(`DICTATE_BEFORE_RUN`), when the GPU is free for about six seconds while that
image's model loads. While it was free the panel kept up as the phone does: a
preview about every half second (8-9 while the 7 s were spoken), the first
words in the box 1.3-1.7 s after the first word, every frame sent in order.
The final, which comes after the speech, was then 2.9-3.7 s after the last
word (the engine's own count 2.8-3.6 s): by then the image had the GPU again.

## Language packs

Everything said and listened for in a language other than English comes from
`<lang dir>/<lang>/daemon/talk.json` (`daemon/divan/talk/phrases.py` lists the
keys and holds the English): the sentences of every read-back and of what
the call says it did, the yes and no phrases, the farewells, what the recogniser writes over silence, the words a sentence does
not end on, and how to pronounce words the Turkish voice would spell out. A
language without a pack is answered in English.

Confirmation answers carry the proposal generation and the first speech window
on the microphone capture clock. The read-back completion uses that same clock;
recognition finishing after playback does not make an earlier answer valid.
Older engine versions could log the recognized words of a short answer they
heard a second time; upgrading does not rewrite existing `talk/engine.log`
files. Owners may remove those old engine logs if needed.
