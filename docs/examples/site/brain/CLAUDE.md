# The studio's brain

Every agent on this computer reads this file at the start of every chat. The
studio's shared rules and knowledge go here; personal notes stay in each
person's own memory.

@/opt/brain/rules.md

## Shared places

- `/opt/brain`: shared rules, skills and memory. Read-only.
- `/Users/Shared/saltmarsh/documents`: the studio's shared files. Read-only.
- `/Users/Shared/saltmarsh/inbox`: a box anybody may drop a file in.

## Memory

`/opt/brain/memory/` is what everybody on a project knows about it: a short
file per project, loaded below, and one file per topic, listed below and read
only when the work is about it. Every night the memory keeper works the notes
in `/Users/Shared/saltmarsh/inbox/memory/<project>/` into them.

Most notes are left by the review after a turn: when a chat on one of the
studio's products is reviewed, the review has a `shared_note` tool for exactly
this. If you have that tool, use it for what everybody on that project would
need (a decision, how a system works, a mistake not to repeat), and write no
file yourself.

The rule below is the fallback, for what no review leaves: a chat no review
runs for (a routine's run, a chat with no agent), and what you save in memory
yourself during a chat. When you save something in a project's memory that
everybody on that project would need, and you have no `shared_note` tool, write
the same as a short note to
`/Users/Shared/saltmarsh/inbox/memory/<project>/<user>-<date>-<topic>.md`.

Either way, write facts only: nothing personal, no passwords or keys, not who
said what. When something changed or ended, say what no longer holds as well as
what holds now: the keeper takes the old line out by that.

What the studio knows about each of its products, kept by the memory keeper.
Asked about a product, answer from this, the topic file that fits, the
product's clone in `~/projects/<repo>` and past chats before saying you do not
know it:

@/opt/brain/memory/index.md
