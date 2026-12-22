#!/usr/bin/env python3
"""The memory keeper (memory-keeper.sh) against a stand-in brain, inbox and
model: a sign-in at its limit hands the night to the next one, the index
imports every product's memory, and no @ is left in a memory file for it to
import. Temp folders only; the model is a shell script."""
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
# writes the product's memory from the note.
model = TMP / "claude"
seen = TMP / "seen"
model.write_text(f"""#!/bin/sh
echo "${{CLAUDE_CONFIG_DIR-unset}}" >> "{seen}"
case "${{CLAUDE_CONFIG_DIR:-}}" in
  */claude-bbb) printf '# Gri Koc\\n- the demo is local\\n- run `pnpm --filter @navi/web test`\\n' > "{brain}/memory/grikoc.md"; echo "grikoc: added" ;;
  *) echo half >> "{brain}/memory/divan.md"; echo stray > "{brain}/memory/stray.md"
     echo "You've hit your weekly limit"; exit 1 ;;
esac
""")
model.chmod(0o755)

def keeper():
    return subprocess.run(["/bin/bash", str(HERE / "memory-keeper.sh")], capture_output=True, text=True,
                          env={**os.environ, "DIVAN_PEOPLE_CONF": str(conf), "DIVAN_ACCOUNTS": str(accounts),
                               "CLAUDE": str(model), "DIVAN_PEOPLE_STATE": str(state)})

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
      "the index imports every product's memory", index)
check(not subprocess.run(git + ["status", "--porcelain"], capture_output=True, text=True).stdout,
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
check(not subprocess.run(git + ["status", "--porcelain"], capture_output=True, text=True).stdout
      and oct((brain / "memory/grikoc.md").stat().st_mode & 0o777) == "0o644",
      "committed, with its mode kept", oct((brain / "memory/grikoc.md").stat().st_mode))

# A memory file grep cannot read stays out of the index rather than in.
(brain / "memory/grikoc.md").chmod(0)
r = keeper()
(brain / "memory/grikoc.md").chmod(0o644)
index = (brain / "memory/index.md").read_text()
check("grikoc.md" not in index and "divan.md" in index and "has an @; left out" in (state / "memory-keeper.log").read_text(),
      "a memory file that cannot be checked is left out of the index, and said so", index)

model.write_text("#!/bin/sh\necho \"You've hit your weekly limit\"; exit 1\n")
(inbox / "grikoc").mkdir(exist_ok=True); (inbox / "grikoc/ann-2026-12-09-x.md").write_text("x\n")
r = keeper()
check(r.returncode != 0 and (inbox / "grikoc/ann-2026-12-09-x.md").exists()
      and "no sign-in could do it" in (state / "memory-keeper.log").read_text(),
      "when every sign-in is at its limit the notes wait in the inbox", r.stderr)

print("failed" if bad else "all good"); sys.exit(bool(bad))
