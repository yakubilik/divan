# The studio's brain

Every agent on this computer reads this file at the start of every chat. The
studio's shared rules and knowledge go here; personal notes stay in each
person's own memory.

@/opt/brain/rules.md

## Shared places

- `/opt/brain`: shared rules, skills and memory. Read-only.
- `/Users/Shared/saltmarsh/documents`: the studio's shared files. Read-only.
- `/Users/Shared/saltmarsh/inbox/memory`: notes for the shared project memory
  (below). Anybody may add one; nobody can list it or read another's.

## Memory

What everybody knows about a company project is in
`/opt/brain/memory/<project>.md`. Read it, if it is there, before you work on
that project.

The moment a lasting fact about a company project comes up in your work (a
decision, how a system works, a mistake not to repeat), leave a note of it for
everybody. The fact is the reason, not where you keep it: do it whether you also
saved it to your own memory, put it in a skill, or saved it nowhere. Your own
memory and skills are read by you alone.

- Write a few lines to
  `/Users/Shared/saltmarsh/inbox/memory/<project>/<user>-<date>-<topic>.md`:
  `<project>` is the repo's name, `<user>` is what `id -un` prints. Make the
  project's folder with `mkdir -p` if need be, and write the file there; do not
  move or copy one in with its old permissions, which the memory keeper cannot
  read.
- Facts only: nothing personal, no passwords or keys, not who said what. What
  matters only to this task or this person is not a note.
- Leave it without asking, and do not check on it: you can list neither the inbox
  nor a project's folder. Every night the memory keeper works the notes into
  `/opt/brain/memory/<project>.md`.
