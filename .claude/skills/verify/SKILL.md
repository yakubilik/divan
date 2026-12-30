---
name: verify
description: Try a change to Divan the way the person will use it before calling it done. Run it, press through it, try to break it, say what was seen. Use after changing the daemon, the panel, the phone app, the queue or a text agents obey.
---
# Does it work for the person?

Tests and `scripts/check.sh` say the code does what the tests ask. This is the
other question: somebody opens it, does the thing, and gets what they wanted.

1. **Say what they can do now** that they could not, in one sentence. That is
   what you try, from the first screen they would open, not from the function.
2. **Run it** (below) and do it once the straight way, looking at the result:
   open every screenshot, read every sentence on it against what is true.
3. **Try to break it**, with what a person really does. Take the ones that fit:
   twice in a row; back, reload or close half way and return; nothing in the
   list yet, and far too much; a long name, another language; the phone's
   width; a second tab with the same thing open; the daemon restarted in the
   middle; the network gone; the answer "no" where you expected "yes".
4. **What failed is fixed and tried again**, with the test that would have
   caught it. What was already broken before your change is said, not fixed.
5. **Say what you did and saw**: the steps, the result, the picture. What you
   could not try is named, with why. "Tests pass" is not an answer here.

A change nobody can see (a refactor, a comment, a test) needs none of this.

## The panel and the daemon

```bash
H=$(sh .claude/skills/verify/daemon.sh start)      # this checkout's code, its own home, no tokens spent
node .claude/skills/verify/look.mjs "$H"           # a first walk; the pictures land in $H
sh .claude/skills/verify/daemon.sh restart "$H"    # after an edit, or to see what a restart does
sh .claude/skills/verify/daemon.sh stop "$H"       # when you are done
```

Copy `look.mjs` into `$H`, write the person's steps in it and run that one, from
this folder too: `node "$H/look.mjs" "$H"`. It presses and types with real events,
so a button under another one fails as it would for them. The agent in there answers from a script; `REAL=1` before `start` gives
real answers on the computer's own sign-in, for a change that needs them. Never
try a change on the daemon that is already running here: it is somebody's.

A request with no screen: `$H/link` holds the token (`t=`), `$H/port` the port and
`$H/python` a Python that has the daemon's packages, for a few lines of `websockets` or
`DIVAN_HOME="$H/home" "$(cat "$H/python")" daemon/scripts/smoke.py --token … --port … --cwd "$H/projects"`.

## The phone app

`cd app && npx expo run:ios` on a simulator of its own (`xcrun simctl create`;
`xcrun simctl shutdown` and `delete` it when you are done), paired with the daemon
above by address and token. In a ticket the simulator is named and locked as the
ticket's rules say. With no Xcode, or for what no simulator shows (a push, the
microphone, the camera), say it was not tried on a phone. The person gets it with
the next build, not with the merge.

## The queue

`sh ustabasi/scripts/test.sh` runs it against a stand-in agent. A changed stage
prompt is tried on the real one: a scratch repository with a fault planted and
a twin without, and the prompt built by `ustabasi/ustabasi/prompts.py`.

## A text agents obey

A prompt line is tried like code: a scratch repository, `claude -p` with the
built text (`daemon/divan/preamble.py`, `build`) and the words a person would
send, once with the line and once without. Look at what it did, not only at
what it said, and include the cases the line must leave alone.
