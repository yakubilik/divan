# Notes for coding agents

This repository is public. Read `CONTRIBUTING.md` before the first edit; these are
the rules agents break:

- **English only.** No Turkish word and no Turkish-only letter in any tracked file:
  code, comments, tests, fixtures, docs, commit messages. Text a feature must carry in
  another language (a prompt a job sends to a Turkish chat, a detector's word list)
  goes inside a marked data block (the marker syntax is in `scripts/audit.py`),
  never inline. When the person you work for writes in Turkish, you answer them in
  Turkish and still write the repository in English.
- **Scan before you push.** `python scripts/audit.py` must print `0 finding(s)`. The
  pre-push hook (`git config core.hooksPath scripts/hooks`) runs it on the pushed
  commit and refuses a red one; do not bypass it with `--no-verify`.
- **Check here, not on GitHub.** `sh scripts/check.sh` runs every CI job on this
  computer, side by side, in about six minutes; it must end `all parts passed`
  before you merge, and that is the check to wait for. GitHub runs the same jobs
  on Linux and the other Pythons: do not wait on that run, read it afterwards
  (`gh run list -L 1`); a red main is still yours to fix.
- **Try it before you call it done.** `.claude/skills/verify/SKILL.md` runs this
  checkout beside the daemon in use and walks the panel; read it whatever tool
  you are, after a change a person can see or feel.
