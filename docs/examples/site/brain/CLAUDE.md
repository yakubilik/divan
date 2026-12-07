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

When you save something in a project's memory that everybody on that project
would need (a decision, how a system works, a mistake not to repeat), write
the same as a short note to
`/Users/Shared/saltmarsh/inbox/memory/<project>/<user>-<date>-<topic>.md`.
Every night the memory keeper works the notes into `/opt/brain/memory/<project>.md`.
Write facts only: nothing personal, no passwords or keys, not who said what.

What the studio knows about each of its products, kept by the memory keeper.
Asked about a product, answer from this, the product's clone in
`~/projects/<repo>` and past chats before saying you do not know it:

@/opt/brain/memory/index.md
