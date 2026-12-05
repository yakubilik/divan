# Privacy Policy — Divan

_Last updated: 2 December 2026_

Divan is a client for a daemon you run yourself. There is no account
to create, no server operated by the developer, and no analytics.

## What the app collects

Nothing. The developer receives no data from this app — not your messages, not
your files, not your identifiers, not crash reports, not usage statistics.

## Where your data goes

The app talks to one thing: the `divan` daemon running on a computer
you own, over your local network or your own private network (for example a
Tailscale tailnet). Everything you type, record or attach goes there and only
there. Chats, transcripts and attachments are stored on that computer, under
your account, and are deleted when you delete them there.

The same is true of the project's desktop panel, which is a browser client for
the same daemon rather than a website: it is served by your own computer, pairs
with a token of its own. Its messages and attachments go to your daemon.
Dictation normally uses a local Whisper model on a paired computer, or an
on-device browser speech model when available. Browser speech can instead use
the browser maker's cloud speech service, depending on the browser and language.
The panel asks for explicit permission before starting that cloud path, including
when a local model is unavailable or fails to install. You can revoke permission
in Settings under dictation. That browser vendor's privacy policy applies to
cloud speech; the developer receives no audio. Local model downloads may contact
the model distributor.

Two exceptions, both of which happen on your computer and not in the app:

- **The coding agent.** The daemon drives a command-line agent (for example
  `claude` or `codex`) that you installed and signed into yourself. Your
  messages reach that vendor's service under your own agreement with them, in
  exactly the way they would if you typed at your own keyboard. Their privacy
  policy applies to that traffic.
  Automatic titles and task summaries send masked, shortened conversation
  excerpts to that same provider and account. Claude chats use Haiku for these
  helpers; Codex chats use their selected Codex model, with no Claude fallback.
  These calls consume that account's allowance. A blocked account gets no new
  helper calls. Hermes background reviews also use the chat's own provider and
  account, with a copy of its conversation and Hermes's memory/skill tools.
- **Voice messages.** If you record one, the daemon transcribes it on the
  computer itself, with a local Whisper model — nothing is uploaded to a
  transcription service. The model is downloaded once, from Hugging Face, the
  first time it is used.

## Voice calls

A call stays on your own equipment. The phone sends what its microphone hears
to your computer, over the same private connection the rest of the app uses,
and the computer does everything else itself: it recognises the speech, a
model on the computer works out the answer, and the computer makes the voice
that reads it back. No audio, transcript or question goes to Apple, to the
developer or to any other service, and the computer keeps neither the audio
nor the transcript once the call has ended: its log holds timings and counts.
The models are downloaded once, from Hugging Face, when the first call is made.

## Push notifications

If you turn on notifications, iOS gives the app a push token. The app sends
that token to your own daemon so it can notify you when a command is waiting
for approval or a turn has finished. The daemon delivers the notification
through Expo's push service, which relays it to Apple. The notification text
is the one your daemon composed. No token or message is sent to the developer.

## Permissions

The camera is used once, to scan the pairing QR code. The microphone is used
while you hold the record button, and for the duration of a voice call. Photo
access is used only for the picture you pick. Face ID / Touch ID, if you enable
it, unlocks the app and confirms dangerous actions; the biometric data never
leaves your device and is never seen by the app.

## Children

The app is not directed at children and collects no data from anyone.

## Changes

Any change to this policy will be published in this file in the public
repository, with the date above updated.

## Contact

Open an issue at <https://github.com/yakubilik/divan/issues>.
