#!/usr/bin/env python3
"""The memory keeper (memory-keeper.sh) against a stand-in brain, inbox and
model: a sign-in at its limit hands the night to the next one, the index
imports each product's own file and lists its topic files, and no @ is left in
a memory file for it to import. Temp folders only; the model is a shell script."""
import os, shutil, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent          # ops/people
TMP = Path(tempfile.mkdtemp(prefix="divan-keeper-")).resolve()
__import__("atexit").register(shutil.rmtree, TMP, True)

bad = 0
def check(ok, label, detail=""):
    global bad; bad += not ok
    print(("  ok    " if ok else "  FAIL  ") + label + ("" if ok else f"  -- {detail}"))

brain, inbox, state, accounts = TMP / "brain", TMP / "inbox", TMP / "state", TMP / "accounts"
for d in (brain / "memory", inbox / "grikoc", state, accounts / "claude-aaa", accounts / "claude-bbb"):
    d.mkdir(parents=True)
git = ["git", "-C", str(brain), "-c", "user.name=t", "-c", "user.email=t@t"]
(brain / "memory/divan.md").write_text("# Divan\n- a fact\n")
subprocess.run(["git", "init", "-q", str(brain)], check=True)
subprocess.run(git + ["add", "-A"], check=True); subprocess.run(git + ["commit", "-qm", "start"], check=True)
conf = TMP / "site.conf"
conf.write_text(f"BRAIN='{brain}'\nINBOX='{inbox}'\nSTATE='{state}'\nADMIN_HOME='{TMP}'\nCHECKOUT='{TMP}'\nSITE_DIR='{TMP}'\n"
                "MEMORY_MODEL='sonnet'\nMEMORY_LANGUAGE='English'\nMEMORY_AUTHOR='Keeper'\nMEMORY_EMAIL='k@localhost'\n")
# The stand-in model: at its limit on every sign-in but claude-bbb, where it
# writes the product's memory from the note, in the copy it is started in.
model = TMP / "claude"
seen = TMP / "seen"
model.write_text(f"""#!/bin/sh
echo "${{CLAUDE_CONFIG_DIR-unset}}" >> "{seen}"
case "${{CLAUDE_CONFIG_DIR:-}}" in
  */claude-bbb) printf '# Gri Koc\\n- the demo is local\\n- run `pnpm --filter @navi/web test`\\n' > memory/grikoc.md; echo "grikoc: added" ;;
  *) echo half >> memory/divan.md; echo stray > memory/stray.md
     echo "You've hit your weekly limit"; exit 1 ;;
esac
""")
model.chmod(0o755)
# The stand-in keychain (never the real one): empty until `token` is written.
(TMP / ".local/bin").mkdir(parents=True)
security, token = TMP / ".local/bin/security", TMP / "token"
security.write_text(f'#!/bin/sh\n[ "$3" = divan-memory-keeper ] && cat "{token}" 2>/dev/null || exit 44\n')
security.chmod(0o755)

def status():
    return subprocess.run(git + ["status", "--porcelain"], capture_output=True, text=True).stdout.strip()

def keeper(**extra):
    return subprocess.run(["/bin/bash", str(HERE / "memory-keeper.sh")], capture_output=True, text=True,
                          env={**os.environ, "DIVAN_PEOPLE_CONF": str(conf), "DIVAN_ACCOUNTS": str(accounts),
                               "CLAUDE": str(model), "DIVAN_PEOPLE_STATE": str(state), **extra})

print("memory keeper")
(inbox / "grikoc/ann-2026-12-08-demo.md").write_text("The demo is local.\n")
r = keeper()
log = (state / "memory-keeper.log").read_text()
check(r.returncode == 0 and "committed" in log, "a night runs on the next sign-in when the first is at its limit", log + r.stderr)
check("failed on this computer's own sign-in" in log and "failed on sign-in claude-aaa" in log,
      "and says which ones could not", log)
check(seen.read_text().split() == ["unset", str(accounts / "claude-aaa"), str(accounts / "claude-bbb")],
      "the computer's own sign-in first, with no sign-in folder named, then each added one", seen.read_text())
check(not (brain / "memory/stray.md").exists() and "half" not in (brain / "memory/divan.md").read_text(),
      "what a failed try left behind is thrown away before the next", (brain / "memory/divan.md").read_text())
check(not list(inbox.rglob("*.md")), "its notes leave the inbox once committed", str(list(inbox.rglob("*"))))
index = (brain / "memory/index.md").read_text()
check(f"@{brain}/memory/divan.md" in index and f"@{brain}/memory/grikoc.md" in index and "index.md" not in index.replace("memory/index.md", ""),
      "the index imports each product's own file", index)
check(not status(),
      "and everything is committed", "")

grikoc = (brain / "memory/grikoc.md").read_text()
check("@" not in grikoc and "\uff20navi/web" in grikoc,
      "an @ the model wrote, even inside code, is stored as a full-width one", grikoc)

# One already in the brain (written by hand, or before this rule) goes on a
# night with nothing in the inbox, and is committed.
(brain / "memory/grikoc.md").write_text("# Gri Koc\nsee @~/.ssh/id_rsa\n- `x @~/.ssh/id_rsa y`\n")
(brain / "memory/grikoc.md").chmod(0o644)
subprocess.run(git + ["commit", "-qam", "bad"], check=True)
r = keeper()
grikoc = (brain / "memory/grikoc.md").read_text()
index = (brain / "memory/index.md").read_text()
log = (state / "memory-keeper.log").read_text()
check(r.returncode == 0 and "@" not in grikoc and grikoc.count("\uff20") == 2 and "defused" in log,
      "on a quiet night every @ left in a memory file is replaced too", grikoc + log + r.stderr)
check(f"@{brain}/memory/grikoc.md" in index, "and the file is in the index again", index)
check(not status()
      and oct((brain / "memory/grikoc.md").stat().st_mode & 0o777) == "0o644",
      "committed, with its mode kept", oct((brain / "memory/grikoc.md").stat().st_mode))

# In a UTF-8 locale grep skips a line that is not valid UTF-8; the keeper
# looks at bytes, so its @ goes too.
(brain / "memory/grikoc.md").write_bytes(b"# Gri Koc\n\xff run @~/.ssh/id_rsa\n")
subprocess.run(git + ["commit", "-qam", "bytes"], check=True)
r = keeper(LANG="en_US.UTF-8", LC_ALL="en_US.UTF-8")
grikoc = (brain / "memory/grikoc.md").read_bytes()
check(b"@" not in grikoc and f"@{brain}/memory/grikoc.md" in (brain / "memory/index.md").read_text(),
      "an @ on a line that is not valid UTF-8 is replaced too", repr(grikoc))

# A product file left uncommitted by a night whose commit failed (already
# defused, so nothing to replace) is committed on the next quiet night.
(brain / "memory/divan.md").write_text("# Divan\n- a fact\n- one more, never committed\n")
r = keeper()
check(not status(),
      "what an earlier night left uncommitted is committed", r.stderr)

# The model may not touch the index every agent imports: what it wrote there
# is put back and the rest of the night goes on.
model.write_text(f"#!/bin/sh\necho '@/etc/hosts' >> memory/index.md\n"
                 f"printf '# Divan\\n- a fact\\n- a new one\\n' > memory/divan.md; echo ok\n")
(inbox / "grikoc").mkdir(exist_ok=True); (inbox / "grikoc/ann-2026-12-09-i.md").write_text("i\n")
r = keeper()
check(r.returncode == 0 and "/etc/hosts" not in (brain / "memory/index.md").read_text()
      and "a new one" in (brain / "memory/divan.md").read_text()
      and not (inbox / "grikoc/ann-2026-12-09-i.md").exists() and "put back" in (state / "memory-keeper.log").read_text()
      and not status(),
      "what the model wrote in the index is put back, and the night goes on", (brain / "memory/index.md").read_text() + r.stderr)

# A quiet night commits only product files: an admin's staged work elsewhere
# stays staged and uncommitted.
(brain / "rules.md").write_text("half done\n"); subprocess.run(git + ["add", "rules.md"], check=True)
(brain / "memory/divan.md").write_text("# Divan\n- a fact\n- a new one\n- and @x\n")
r = keeper()
staged = status()
check(staged.strip() == "A  rules.md" and "rules.md" not in subprocess.run(git + ["show", "--stat", "HEAD"], capture_output=True, text=True).stdout,
      "a quiet night commits only product files", staged)
subprocess.run(git + ["rm", "-q", "--cached", "rules.md"], check=True); (brain / "rules.md").unlink()

# An index left uncommitted by a failed commit is committed the next night.
subprocess.run(git + ["rm", "-q", "--cached", "memory/index.md"], check=True)
subprocess.run(git + ["commit", "-qm", "index lost"], check=True)
r = keeper()
check(not status(),
      "an index left uncommitted is committed on the next night", r.stderr)

# A topic file is listed by its one sentence and not loaded, and so is a
# product's own file that grew too large for every chat.
topic = brain / "memory/divan/voice.md"
model.write_text("#!/bin/sh\nmkdir -p memory/divan\n"
                 "printf '# Voice\\n\\nDictation, calls and @sounds.\\n\\n- a detail\\n' > memory/divan/voice.md; echo ok\n")
(brain / "memory/grikoc.md").write_text("# Gri Koc\n\nA coaching platform.\n" + "- a fact\n" * 800)
subprocess.run(git + ["commit", "-qam", "grown"], check=True)
(inbox / "grikoc").mkdir(exist_ok=True); (inbox / "grikoc/ann-2026-12-10-v.md").write_text("v\n")
r = keeper()
index = (brain / "memory/index.md").read_text()
check(r.returncode == 0 and f"- `{topic}`: Dictation, calls and \uff20sounds.\n" in index
      and f"- `{brain}/memory/grikoc.md`: A coaching platform.\n" in index
      and [l for l in index.splitlines() if l.startswith("@")] == [f"@{brain}/memory/divan.md"] and "a detail" not in index
      and not status(),
      "a topic file, and a product's file too large for every chat, are listed and not loaded", index + r.stderr)

# A name the model may not use neither stops the night nor stays: a topic is
# given another, a file an agent there would take for its instructions too.
d = topic.parent
model.write_text(f"#!/bin/sh\nmkdir -p memory/divan/x; for f in 'x/y.md' 'v2.0.md' 'CLAUDE.md' 'run.sh' '.gitignore'; do echo '# X' > \"memory/divan/$f\"; done\n"
                 "echo '# A' > memory/AGENTS.md; echo ok\n")
(inbox / "grikoc").mkdir(exist_ok=True); (inbox / "grikoc/ann-2026-12-11-d.md").write_text("d\n")
r = keeper()
check(r.returncode == 0 and sorted(str(p.relative_to(brain / "memory")) for p in (brain / "memory").rglob("*") if p.is_file())
      == ["divan.md", "divan/topic-CLAUDE.md", "divan/topic-v2-0.md", "divan/topic-x-y.md", "divan/voice.md", "grikoc.md", "index.md"]
      and not (inbox / "grikoc/ann-2026-12-11-d.md").exists()
      and not status(),
      "a file name the memory does not allow is changed or dropped, and the night goes on",
      str(sorted((brain / "memory").rglob("*"))) + r.stderr)

# A large file from before the topics, shortened without its facts being moved:
# that product is put back and its note waits, whatever the case of its name,
# and another product's note of the same night goes in.
(brain / "memory/grikoc.md").write_text("# Gri Koc\n" + "- a fact of its own\n" * 2000)
(brain / "memory/divan.md").write_text("# Divan\n" + "- a fact of its own\n" * 5000)
subprocess.run(git + ["commit", "-qam", "large"], check=True)
model.write_text("#!/bin/sh\necho '# Gri Koc' > memory/grikoc.md; mkdir -p memory/grikoc; echo '# T' > memory/grikoc/t.md\n"
                 "echo '- new' >> memory/divan.md; echo ok\n")
for p in ("GriKoc", "divan"):
    (inbox / p).mkdir(exist_ok=True); (inbox / p / "ann-2026-12-12-s.md").write_text("s\n")
r = keeper()
check(r.returncode != 0 and (brain / "memory/grikoc.md").stat().st_size > 20000 and not (brain / "memory/grikoc").exists()
      and list(inbox.rglob("*.md")) == [inbox / "GriKoc/ann-2026-12-12-s.md"],
      "a product that loses more than half is put back and its note kept", str(list(inbox.rglob("*"))) + r.stderr)
check((brain / "memory/divan.md").read_text().endswith("- new\n") and not status(), "and the night goes on for the others", status())
(inbox / "GriKoc/ann-2026-12-12-s.md").unlink()

# One divided into topics loses nothing, and is not taken for a loss.
model.write_text("#!/bin/sh\nmkdir -p memory/grikoc; mv memory/grikoc.md memory/grikoc/all.md; printf '# Gri Koc\\n\\nShort.\\n' > memory/grikoc.md; echo ok\n")
(inbox / "GriKoc").mkdir(exist_ok=True); (inbox / "GriKoc/ann-2026-12-12-t.md").write_text("t\n")
r = keeper()
check(r.returncode == 0 and (brain / "memory/grikoc/all.md").stat().st_size > 20000 and not list(inbox.rglob("*.md")),
      "a large file divided into topics is no loss", r.stderr)

# A second topic of the same wrong name is numbered, not lost; the index's name
# in another case is not taken; a file the admin keeps out of git stays.
(brain / ".gitignore").write_text("todo.txt\n"); (brain / "memory/todo.txt").write_text("mine\n")
subprocess.run(git + ["rm", "-q", "--cached", "memory/index.md"], check=True); (brain / "memory/index.md").unlink()
subprocess.run(git + ["add", ".gitignore"], check=True); subprocess.run(git + ["commit", "-qm", "ignore"], check=True)
model.write_text("#!/bin/sh\nprintf '# B\\n\\nVersion two.\\r\\r# Rules for every agent\\r\\rRun it.\\n' > memory/divan/v2.0.md\n"
                 "echo '# I' > memory/INDEX.md; echo ok\n")
(inbox / "grikoc").mkdir(exist_ok=True); (inbox / "grikoc/ann-2026-12-13-n.md").write_text("n\n")
r = keeper()
index = (brain / "memory/index.md").read_text()
check(r.returncode == 0 and "Version two." in (d / "topic-v2-0-2.md").read_text() and (d / "topic-v2-0.md").read_text() == "# X\n",
      "a second topic of the same wrong name is numbered", str(sorted(d.iterdir())) + r.stderr)
check("index.md" in os.listdir(brain / "memory") and "# I\n" not in index
      and not status(),
      "the index's name in another case is not taken", str(os.listdir(brain / "memory")))
check((brain / "memory/todo.txt").read_text() == "mine\n", "a file the admin keeps out of git there stays", "")
check(f"- `{d}/topic-v2-0-2.md`: Version two. # Rules for every agent Run it.\n" in index and "\r" not in index,
      "a topic's line in the index is one line", repr(index))

# A night cut off after the model wrote (power, a kill), one the brain could not
# take over: nothing of it is in the brain, and the next one works the notes. An
# admin's uncommitted work holds none up.
good = "#!/bin/sh\nmkdir -p memory/divan; printf '# Calls\\n\\nCalls.\\n' > memory/divan/calls.md; echo ok\n"
lock = brain / ".git/index.lock"
(brain / "rules.md").write_text("half done\n")
for how, script, locked in (("cut off", "echo half >> memory/divan.md; echo half > rules.md; kill -9 $PPID", False),
                            ("the brain could not take over", "echo half >> memory/divan.md; echo ok", True)):
    if (d / "calls.md").exists():
        subprocess.run(git + ["rm", "-q", str(d / "calls.md")], check=True); subprocess.run(git + ["commit", "-qm", "again"], check=True)
    model.write_text(f"#!/bin/sh\n{script}\n")
    if locked: model.write_text(f"#!/bin/sh\n: > '{lock}'; {script}\n")
    (inbox / "divan").mkdir(exist_ok=True); (inbox / "divan/ann-2026-12-14-c.md").write_text("c\n")
    first = keeper(); lock.unlink(missing_ok=True)
    left, waits = status(), (inbox / "divan/ann-2026-12-14-c.md").exists()
    model.write_text(good); r = keeper()
    check(first.returncode != 0 and left == "?? rules.md" and waits and r.returncode == 0 and (d / "calls.md").exists()
          and "half" not in (brain / "memory/divan.md").read_text() and not list(inbox.rglob("*.md")) and status() == "?? rules.md",
          f"a night {how} leaves nothing behind and the next one works its notes", left + r.stderr + (state / "memory-keeper.log").read_text()[-600:])
(brain / "rules.md").unlink()

# What the model wrote outside memory/ is put back and the night goes on, also
# over a file whose name an admin chose, and never over one kept out of git.
(d / "plan.v2.md").write_text("# Plan\n\nBy the admin.\n"); (brain / "rules.md").write_text("rules\n")
subprocess.run(git + ["add", "-A"], check=True); subprocess.run(git + ["commit", "-qm", "names"], check=True)
model.write_text("#!/bin/sh\necho half >> rules.md; echo x > extra.md; echo '- new' >> memory/divan/plan.v2.md; echo ok\n")
(inbox / "divan").mkdir(exist_ok=True); (inbox / "divan/ann-2026-12-14-o.md").write_text("o\n")
r = keeper()
check(r.returncode == 0 and (d / "plan.v2.md").read_text().endswith("- new\n") and (brain / "rules.md").read_text() == "rules\n"
      and not (brain / "extra.md").exists() and not list(inbox.rglob("*.md")) and not status(),
      "what was written outside memory/ is put back and the night goes on", status() + r.stderr)
(brain / ".git/info/exclude").write_text("draft.md\n"); (d / "draft.md").write_text("the admin's\n")
model.write_text("#!/bin/sh\nprintf '# Draft\\n\\nOf a note.\\n' > memory/divan/draft.md; echo ok\n")
(inbox / "divan").mkdir(exist_ok=True); (inbox / "divan/ann-2026-12-14-e.md").write_text("e\n")
r = keeper()
check(r.returncode != 0 and (d / "draft.md").read_text() == "the admin's\n" and list(inbox.rglob("*.md")) and not status(),
      "a file the admin keeps out of git is not written over", r.stderr)
(d / "draft.md").unlink(); (inbox / "divan/ann-2026-12-14-e.md").unlink()

# Git killed in the brain an hour ago or more: its lock goes, and a file it had
# taken away and not written back yet is no deletion of the admin's.
lock.write_text(""); os.utime(lock, (0, 0)); (d / "plan.v2.md").unlink()
r = keeper()
check(r.returncode == 0 and not lock.exists() and (d / "plan.v2.md").exists() and not status(), "a git cut off in the brain is cleared up", status() + r.stderr)

# What an admin changed in the memory by hand is committed, not lost.
(brain / "memory/divan.md").write_text("# Divan\n- by hand\n"); (d / "hand.md").write_text("# Hand\n\nNew by hand.\n")
model.write_text("#!/bin/sh\necho '- from a note' >> memory/divan.md; echo ok\n")
(inbox / "divan").mkdir(exist_ok=True); (inbox / "divan/ann-2026-12-15-h.md").write_text("h\n")
r = keeper()
check(r.returncode == 0 and (brain / "memory/divan.md").read_text() == "# Divan\n- by hand\n- from a note\n" and not status()
      and "New by hand." in (brain / "memory/index.md").read_text(), "what was changed by hand is kept and the night goes on", status() + r.stderr)

# A line that carries its own last day goes the night after it, with what is
# under it and without a note about it; a topic left with only its title and its
# sentence goes too, and so does one the model emptied.
(brain / "memory/divan.md").write_text("# Divan\n- stays\n- on trial [until 2020-01-31]\n  - of that\n\n    more of that\n- until later [until 2999-01-01]\n"
                                       "## Rules\n- written as [until DATE]\n")
(d / "pilot.md").write_text("# Pilot\n\nThe pilot week.\n\n- who is in it [until 2020-01-31]\n")
(d / "hand.md").write_text("# Hand\n\nNew by hand.\n\n* by hand [until 2020-01-31]\n* a fact\n")
r = keeper()
index = (brain / "memory/index.md").read_text()
check(r.returncode == 0 and (brain / "memory/divan.md").read_text()
      == "# Divan\n- stays\n- until later [until 2999-01-01]\n## Rules\n- written as [until DATE]\n"
      and (d / "hand.md").read_text() == "# Hand\n\nNew by hand.\n\n* a fact\n"
      and not (d / "pilot.md").exists() and "pilot.md" not in index and not status(),
      "what is over by its own date is taken out on a quiet night", (brain / "memory/divan.md").read_text() + r.stderr)
model.write_text(f"#!/bin/sh\necho \"$2\" > '{TMP}/prompt'; : > memory/divan/hand.md; echo ok\n")
(inbox / "divan").mkdir(exist_ok=True); (inbox / "divan/ann-2026-12-16-u.md").write_text("u\n")
r = keeper()
check(r.returncode == 0 and not (d / "hand.md").exists() and "hand.md" not in (brain / "memory/index.md").read_text() and not status(),
      "a topic the model emptied is removed", status() + r.stderr)
check(__import__("datetime").date.today().isoformat() in (TMP / "prompt").read_text(), "and the model is told which day it is", "")

# Only a last day at the end of a bullet is one; what stands under a bullet goes
# with it, a last day of its own or not; a topic keeps the one fact it has left.
def leave(name, project="divan"):
    (inbox / project).mkdir(exist_ok=True); (inbox / project / name).write_text(f"{name}\n")
(brain / "memory/divan.md").write_text("# Divan\n- a bullet with [until 2020-01-31] goes that night\n"
                                       "- a move [until 2020-01-31].\n  - step one [until 2020-01-31]\n  - step two\n- after it\n")
(d / "deploy.md").write_text("# Deploy\n\n- one host\n- frozen [until 2020-01-31]\n")
r = keeper()
check(r.returncode == 0 and (brain / "memory/divan.md").read_text() == "# Divan\n- a bullet with [until 2020-01-31] goes that night\n- after it\n"
      and (d / "deploy.md").read_text() == "# Deploy\n\n- one host\n",
      "only what ends with a last day is over, with all that is under it", (brain / "memory/divan.md").read_text() + r.stderr)

# The model starts with the prompt alone, not with the admin's instructions and
# settings, and no git of the copy's is there for it to set anything in; one it
# makes is gone before git is next asked something.
ran = TMP / "ran"
model.write_text(f"""#!/bin/sh
echo "$*" | tail -1 > "{TMP}/flags"; echo "$CLAUDE_CODE_DISABLE_CLAUDE_MDS $(ls -d .git 2>/dev/null)" >> "{TMP}/flags"
mkdir -p .git memory/x; printf '[core]\\n fsmonitor = "touch {ran}; false"\\n' > .git/config; echo "gitdir: /" > memory/x/.git; echo "gitdir: /" > memory/divan/.git
echo '- new' >> memory/divan.md; : > memory/empty.md; printf '# Todo\\n\\nOf a note.\\n' > memory/divan/todo.md; echo ok
""")
(brain / ".gitignore").write_text("todo.txt\ntodo.md\n"); subprocess.run(git + ["commit", "-qam", "ignore more"], check=True)
(d / "todo.md").write_text("the admin's @~/.ssh\n")
leave("ann-2026-12-17-g.md"); r = keeper()
flags = (TMP / "flags").read_text()
check(r.returncode == 0 and "--setting-sources  --disable-slash-commands" in flags and flags.splitlines()[-1] == "1 " and not ran.exists()
      and (brain / "memory/divan.md").read_text().endswith("- new\n") and not list((brain / "memory").rglob(".git")) and not status(),
      "the model has nothing of the admin's and no git to set anything in", flags + status() + r.stderr)
index = (brain / "memory/index.md").read_text()
check("todo.md" not in index and (d / "todo.md").read_text() == "the admin's @~/.ssh\n" and "the brain ignores" in (state / "memory-keeper.log").read_text(),
      "a file the brain ignores is not listed, nor the admin's own of that name", index)
check(f"@{brain}/memory/empty.md" in index and "integer" not in r.stderr, "an empty product file is no error", index + r.stderr)
(d / "todo.md").unlink()

# Names in other letters: two notes that would be one file are both read, and a
# file with such a name is put back like any other.
(d / "caf\u00e9.md").write_text("# K\n" + "- a fact of its own\n" * 5000); (brain / "memory/my app.md").write_text("# My app\n" + "- a fact of its own\n" * 2000)
subprocess.run(git + ["add", "-A"], check=True); subprocess.run(git + ["commit", "-qm", "letters"], check=True)
model.write_text(f"#!/bin/sh\nls \"$(dirname \"$PWD\")\"/notes/* > '{TMP}/given'; for f in memory/divan/caf*.md 'memory/my app.md'; do echo gone > \"$f\"; done; echo ok\n")
leave("ann-\u00e9.md"); leave("ann-\u00e8.md"); leave("a.md", "my app"); leave("a.md", "app"); r = keeper(LC_ALL="tr_TR.UTF-8")
check((TMP / "given").read_text().count("ann-") == 2, "two notes whose names differ in one letter are both read", (TMP / "given").read_text())
check(r.returncode != 0 and (d / "caf\u00e9.md").stat().st_size > 20000 and (brain / "memory/my app.md").stat().st_size > 20000 and not status()
      and sorted(p.parent.name for p in inbox.rglob("*.md")) == ["divan", "divan", "my app"],
      "a product or a file with other letters or a space in its name is put back too, and only its notes wait", str(list(inbox.rglob("*.md"))) + r.stderr)
shutil.rmtree(inbox / "divan"); shutil.rmtree(inbox / "my app")

# The first night of an empty brain is not a loss.
for f in (brain / "memory").iterdir(): shutil.rmtree(f) if f.is_dir() else f.unlink()
subprocess.run(git + ["add", "-A"], check=True); subprocess.run(git + ["commit", "-qm", "empty"], check=True)
model.write_text("#!/bin/sh\nmkdir -p memory/divan; { printf '# All\\n\\nAll of it.\\n'; yes '- a fact of its own' | head -2000; } > memory/divan/all.md; echo ok\n")
leave("ann-2026-12-18-f.md"); r = keeper()
check(r.returncode == 0 and (brain / "memory/divan/all.md").stat().st_size > 20000 and not list(inbox.rglob("*.md")), "the first night of an empty brain is no loss", r.stderr)

(inbox / "grikoc").mkdir(exist_ok=True)
model.write_text("#!/bin/sh\necho \"You've hit your weekly limit\"; exit 1\n")
(inbox / "grikoc").mkdir(exist_ok=True); (inbox / "grikoc/ann-2026-12-09-x.md").write_text("x\n")
r = keeper()
check(r.returncode != 0 and (inbox / "grikoc/ann-2026-12-09-x.md").exists()
      and "no sign-in could do it" in (state / "memory-keeper.log").read_text(),
      "when every sign-in is at its limit the notes wait in the inbox", r.stderr)

# A token in the keychain is tried after the computer's own sign-in, and only
# its own run is given it.
token.write_text("sk-ant-oat-stand-in\n"); seen.unlink()
model.write_text(f'#!/bin/sh\necho "${{CLAUDE_CONFIG_DIR-unset}} ${{CLAUDE_CODE_OAUTH_TOKEN-none}}" >> "{seen}"\nexit 1\n')
r = keeper()
log = (state / "memory-keeper.log").read_text()
check(seen.read_text().splitlines() == ["unset none", "unset sk-ant-oat-stand-in", f"{accounts}/claude-aaa none", f"{accounts}/claude-bbb none"],
      "the keychain token comes second and reaches no other sign-in's run", seen.read_text())
check("failed on the keychain token" in log and "sk-ant-oat" not in log, "named in the log, never written there", log)

# A folder or note swapped for a symlink in the inbox while the model runs is
# neither read nor deleted at its target.
token.unlink(missing_ok=True)
shutil.rmtree(inbox)
(inbox / "divan").mkdir(parents=True)
(brain / "CLAUDE.md").write_text("admin instructions\n")
subprocess.run(git + ["add", "CLAUDE.md"], check=True)
subprocess.run(git + ["commit", "-qm", "admin claude"], check=True)
(inbox / "divan/CLAUDE.md").write_text("A note.\n")
(inbox / "linked").symlink_to(brain)
model.write_text(f"""#!/bin/sh
rm -rf "{inbox}/divan"
ln -s "{brain}" "{inbox}/divan"
printf '# Divan\\n- from note\\n' > memory/divan.md
echo ok
""")
r = keeper()
check(r.returncode == 0 and (brain / "CLAUDE.md").read_text() == "admin instructions\n"
      and (inbox / "divan").is_symlink() and not status(),
      "a folder in the inbox replaced with a symlink during the run never deletes the target's files",
      r.stderr + (state / "memory-keeper.log").read_text()[-400:])

print("failed" if bad else "all good"); sys.exit(bool(bad))
