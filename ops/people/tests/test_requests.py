#!/usr/bin/env python3
"""Prototypes and production requests, end to end in a temp folder: the mirror
step of update-people.sh against a file:// remote, a person's divan-request,
the admin's `divan-people requests` with stand-ins for `ustabasi add`, `sudo
divan-person tell`, the admin's daemon and launchctl, divan-person tell's own
checks, and divan-people install under a prefix, run twice. No sudo, no
network."""
import hashlib, importlib.machinery, importlib.util, io, json, os, shutil, stat, subprocess, sys, tempfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent          # ops/people
TMP = Path(tempfile.mkdtemp(prefix="divan-requests-")).resolve()
# macOS gives a new folder its parent's group (/tmp: wheel) and drops the setgid bit for a group that is not ours.
os.chown(TMP, -1, os.getgid())
__import__("atexit").register(shutil.rmtree, TMP, True)
ME = __import__("pwd").getpwuid(os.getuid()).pw_name
ROOT, REPOS, PROJECTS, BIN = TMP / "spool", TMP / "repos", TMP / "projects", TMP / "bin"
for d in (ROOT, REPOS, PROJECTS, BIN):
    d.mkdir()
(TMP / "gitconfig").write_text("[user]\n\tname = Test\n\temail = test@example.invalid\n[init]\n\tdefaultBranch = main\n")
# A site pack of this user's, and the site.conf divan-people would write for it.
PACK = TMP / "site"; PACK.mkdir(mode=0o700)
(PACK / "site.json").write_text(json.dumps({"admin": {"user": ME},
                                             "paths": {"state": str(TMP / "state")}}))
(PACK / "messages.json").write_text("{}")
CONF = TMP / "site.conf"
_r = subprocess.run([sys.executable, str(HERE / "divan-people"), "site", "--site", str(PACK)], capture_output=True, text=True)
assert _r.returncode == 0, _r.stderr
CONF.write_text(_r.stdout)
ENV = {**os.environ, "GIT_CONFIG_GLOBAL": str(TMP / "gitconfig"), "GIT_CONFIG_NOSYSTEM": "1",
       "DIVAN_REQUEST_ROOT": str(ROOT), "DIVAN_REPOS": str(REPOS), "DIVAN_PROJECTS": str(PROJECTS),
       "DIVAN_REPOS_CONF": str(TMP / "repos.conf"), "UPDATE_PEOPLE_LOG": str(TMP / "update.log"),
       "DIVAN_PEOPLE_CONF": str(CONF), "DIVAN_SITE_DIR": str(PACK), "DIVAN_PEOPLE_STATE": str(TMP / "state"),
       "USTABASI": str(BIN / "ustabasi"), "USTABASI_CONFIG": str(TMP / "ustabasi.json"),
       "DIVAN_PY": str(BIN / "divan-py"), "DIVAN_REQUESTS_TOLD": str(TMP / "told.json"),
       "DIVAN_PEOPLE_AGENTS": str(TMP / "agents"), "DIVAN_HOME": str(TMP / "divan-home"),
       "DIVAN_PEOPLE_MESSAGES": str(PACK / "messages.json"),
       "PATH": f"{BIN}:{os.environ['PATH']}", "XPC_SERVICE_NAME": "", "DIVAN_CHAT_ID": ""}
os.environ.update(ENV)

bad = 0
def check(ok, label, detail=""):
    global bad; bad += not ok
    print(("  ok    " if ok else "  FAIL  ") + label + ("" if ok else f"  -- {detail}"))

def run(*cmd, cwd=None, env=None, ok=True):
    r = subprocess.run([str(c) for c in cmd], cwd=cwd, env={**ENV, **(env or {})}, capture_output=True, text=True)
    if ok and r.returncode != 0:
        raise SystemExit(f"{cmd} failed: {r.stdout}{r.stderr}")
    return r
def git(*a, cwd=None): return run("git", *a, cwd=cwd).stdout.strip()
def send_tool(*a, cwd=None, env=None): return run(sys.executable, HERE / "root" / "divan-request", *a, cwd=cwd, env=env, ok=False)
def admin(*a, env=None): return run(sys.executable, HERE / "divan-people", "requests", *a, env=env, ok=False)
def mirrors(): return run("bash", HERE / "update-people.sh", "mirrors", ok=False)
def log_lines(): return (TMP / "update.log").read_text().splitlines() if (TMP / "update.log").exists() else []

def tree(root, skip=()):
    """Every entry under root with its kind, mode and content: what 'changed' means here."""
    out = {}
    for p in sorted(Path(root).rglob("*")):
        rel = str(p.relative_to(root))
        if any(rel == s or rel.startswith(s + "/") for s in skip):
            continue
        st = os.lstat(p)
        body = os.readlink(p) if stat.S_ISLNK(st.st_mode) else (
            hashlib.sha256(p.read_bytes()).hexdigest() if stat.S_ISREG(st.st_mode) else "")
        out[rel] = (oct(st.st_mode), st.st_uid, st.st_gid, body)
    return out

# --- 1. the mirror step of update-people.sh ------------------------------------------------------
print("mirrors (update-people.sh)")
up = TMP / "upstream"; up.mkdir(); git("init", "-q", cwd=up)
(up / "app.txt").write_text("v1\n"); git("add", ".", cwd=up); git("commit", "-qm", "one", cwd=up)
(TMP / "repos.conf").write_text(f"# test\nshop file://{up}\nnot a line at all\nbad/name file://{up}\n")
REPOS.chmod(0o2750)
r = mirrors()
M = REPOS / "shop.git"
check(r.returncode == 0 and M.is_dir(), "a new repo is mirrored", r.stderr)
check(git("rev-parse", "--is-bare-repository", cwd=M) == "true", "the mirror is bare")
check(git("rev-parse", "main", cwd=M) == git("rev-parse", "HEAD", cwd=up), "it has upstream's main")
modes = {(stat.S_IMODE(os.lstat(p).st_mode), p.is_dir()) for p in M.rglob("*") if not p.is_symlink()}
check({m for m, d in modes if d} | {stat.S_IMODE(M.stat().st_mode)} == {0o2750}, "every folder in it is 2750", modes)
check({m for m, d in modes if not d} == {0o640}, "every file in it is 0640", modes)
check({p.stat().st_gid for p in M.rglob("*")} == {REPOS.stat().st_gid}, "everything has the mirrors folder's group")
check(not any(p.name.startswith(".") for p in REPOS.iterdir()), "no half-made mirror is left beside it")
check(sum("not NAME URL" in ln for ln in log_lines()) == 2, "the two bad lines of repos.conf are logged and skipped", log_lines())
(TMP / "repos.conf").write_text(f"shop file://{up}\n")
(up / "app.txt").write_text("v2\n"); git("commit", "-qam", "two", cwd=up)
git("branch", "gone", cwd=up)
mirrors()
check(git("rev-parse", "main", cwd=M) == git("rev-parse", "HEAD", cwd=up), "an existing mirror is fetched")
git("branch", "-D", "gone", cwd=up); mirrors()
check(run("git", "rev-parse", "--verify", "-q", "refs/heads/gone", cwd=M, ok=False).returncode != 0, "a branch deleted upstream is pruned")
before, lines = tree(M), len(log_lines())
mirrors()
check(tree(M) == before and len(log_lines()) == lines, "a second run with nothing new changes nothing and logs nothing")
(TMP / "repos.conf").write_text(f"shop file://{TMP}/no-such-repo\n")
r = mirrors()
new = log_lines()[lines:]
check(r.returncode == 0 and tree(M) == before, "a failed fetch leaves the old mirror untouched", r.stderr)
check(len(new) == 1 and "fetching shop failed" in new[0], "and logs one line", new)
(TMP / "repos.conf").write_text(f"shop file://{up}\n")

# --- 2. a person's prototype and request ----------------------------------------------------
print("divan-request send")
ADMIN_CLONE = PROJECTS / "shop"
run("git", "clone", "-q", up, ADMIN_CLONE)                 # the admin's clone, now one commit behind
(up / "app.txt").write_text("v3\n"); git("commit", "-qam", "three", cwd=up); mirrors()
main3 = git("rev-parse", "main", cwd=M)
clone = TMP / "home" / "projects" / "shop-dark"
run("git", "clone", "-q", M, clone)
git("switch", "-qc", "dark", cwd=clone)
(clone / "app.txt").write_text("v3 dark\n"); git("commit", "-qam", "dark mode", cwd=clone)
tip = git("rev-parse", "HEAD", cwd=clone)
SP = ROOT / ME; SP.mkdir(mode=0o700)
OTHER = ROOT / "other"; OTHER.mkdir(mode=0o700)
outside_before = tree(TMP, skip=(f"spool/{ME}", "home"))
WHY = "Dark theme: so that the eyes of teachers who work at night do not tire. \u00c9t\u00e9 \u2014 caf\u00e9."
r = send_tool("send", "--repo", "shop", "--branch", "dark", "--title", "Dark mode", "--why", WHY,
          "--preview", "the panel in dark colours", cwd=clone, env={"USER": "other", "LOGNAME": "other"})
check(r.returncode == 0, "send succeeds", r.stderr)
ids = [p.name for p in SP.iterdir()]
check(len(ids) == 1 and not ids[0].startswith("."), "one request folder, nothing half-written left", ids)
RID = ids[0]
req = json.loads((SP / RID / "request.json").read_text())
check(sorted(os.listdir(SP / RID)) == ["change.bundle", "request.json"], "it holds request.json and change.bundle")
check(req == {"id": RID, "person": ME, "repo": "shop", "base_commit": main3, "branch": "dark", "title": "Dark mode",
              "what_and_why": WHY, "preview_note": "the panel in dark colours"}, "request.json is complete", req)
check(run("git", "bundle", "verify", "-q", SP / RID / "change.bundle", cwd=M, ok=False).returncode == 0,
      "the bundle verifies against the mirror")
check(tree(TMP, skip=(f"spool/{ME}", "home")) == outside_before and not os.listdir(OTHER),
      "with USER=other it wrote only under its own user's folder, nothing elsewhere")

# the write is atomic: a failure half-way leaves nothing behind
ldr = importlib.machinery.SourceFileLoader("divan_request", str(HERE / "root" / "divan-request"))
mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("divan_request", ldr)); ldr.exec_module(mod)
def boom(*a, **k): raise OSError("disk full")
real_dump, mod.json.dump = mod.json.dump, boom
cwd = os.getcwd(); os.chdir(clone)
try:
    err = io.StringIO()
    with redirect_stderr(err):
        try: mod.main(["send", "--repo", "shop", "--branch", "dark", "--title", "T", "--why", "W"])
        except OSError: pass
finally:
    os.chdir(cwd); mod.json.dump = real_dump
check(sorted(os.listdir(SP)) == [RID], "a send that fails half-way leaves nothing in the spool", os.listdir(SP))

print("divan-request refuses")
for label, args, words in [
        ("a repo with a path in it", ["--repo", "../shop"], "company repo"),
        ("a repo that is not mirrored", ["--repo", "nothere"], "no company repo"),
        ("a branch with ..", ["--branch", "a/../b"], "branch"),
        ("a branch that does not exist", ["--branch", "nope"], "no branch nope"),
        ("an empty why", ["--why", " "], "--why is empty"),
        ("a title with a control character", ["--title", "a\x1b[2Jb"], "no control characters")]:
    a = {"--repo": "shop", "--branch": "dark", "--title": "T", "--why": "W"}
    a.update(dict(zip(args[::2], args[1::2])))
    r = send_tool("send", *[x for kv in a.items() for x in kv], cwd=clone)
    check(r.returncode == 1 and words in r.stderr, f"refused: {label}", r.stderr)
for flag in ("--person", "--out", "--spool"):
    r = send_tool("send", "--repo", "shop", "--branch", "dark", "--title", "T", "--why", "W", flag, "x", cwd=clone)
    check(r.returncode == 2, f"there is no {flag} to aim it elsewhere", r.stderr)
r = send_tool("send", "--repo", "shop", "--branch", "main", "--title", "T", "--why", "W", cwd=clone)
check(r.returncode == 1 and "nothing" in r.stderr, "refused: a branch with no change", r.stderr)
check(sorted(os.listdir(SP)) == [RID], "the refused sends wrote nothing")
# its own folder swapped for a link to somewhere else
os.rename(SP, TMP / "real-spool"); elsewhere = TMP / "elsewhere"; elsewhere.mkdir(); os.symlink(elsewhere, SP)
r = send_tool("send", "--repo", "shop", "--branch", "dark", "--title", "T", "--why", "W", cwd=clone)
check(r.returncode == 1 and "not a plain folder" in r.stderr and not os.listdir(elsewhere),
      "refused: its own folder is a link (nothing written through it)", r.stderr)
os.unlink(SP); os.rename(TMP / "real-spool", SP)
r = send_tool("status")
check(r.returncode == 0 and RID in r.stdout and " new " in r.stdout, "status lists it as new", r.stdout)

# --- 3. the admin ---------------------------------------------------------------------------
print("divan-people requests")
(BIN / "ustabasi").write_text(f"""#!/bin/sh
if [ "$1" = "cancel" ]; then
  echo "$2" >> {TMP}/ustabasi.cancelled
  [ -f {TMP}/ustabasi.cancel_fail ] && {{ echo "#$2 is already done" >&2; exit 1; }}
  echo "#$2 cancelled"
  exit 0
fi
printf '%s\\n' "$@" > {TMP}/ustabasi.args
echo "$USTABASI_CONFIG" > {TMP}/ustabasi.config
[ -f {TMP}/ustabasi.fail ] && {{ echo "title must be in English" >&2; exit 1; }}
echo "#42 queued: $8  (worker opus, verifier opus)"
""")
(BIN / "ustabasi").chmod(0o755)
# `sudo -n divan-person tell NAME` and the admin's daemon: each call and its stdin, one file per call.
for name, out in (("sudo", "told"), ("divan-py", "posted")):
    (BIN / name).write_text(f"""#!/bin/sh
[ -f {TMP}/{name}.fail ] && {{ echo "nothing answers" >&2; exit 1; }}
n=$(ls {TMP} | grep -c '^{out}-')
echo "$*" > {TMP}/{out}-$n.args; cat > {TMP}/{out}-$n
""")
    (BIN / name).chmod(0o755)
def calls(out):
    """The calls made since last asked: [(args, stdin)]."""
    got = []
    for f in sorted(TMP.glob(f"{out}-*"), key=lambda f: f.name):
        if not f.name.endswith(".args"):
            got.append((Path(str(f) + ".args").read_text().strip(), f.read_text())); f.unlink(); Path(str(f) + ".args").unlink()
    return got
r = admin("list", "--new")
check(r.returncode == 0 and f"{ME}/{RID}" in r.stdout and "Dark theme" in r.stdout, "list --new shows it, with their words", r.stdout)
r = admin("show", RID)
check(r.returncode == 0 and WHY in r.stdout and "verifies" in r.stdout
      and f"tip:     {tip}" in r.stdout and "commits:\n" in r.stdout and "diffstat:\n" in r.stdout,
      "show prints the tip commit, commit list, diffstat and checks the bundle", r.stdout + r.stderr)
head_before, status_before = git("rev-parse", "HEAD", cwd=ADMIN_CLONE), git("status", "--porcelain", cwd=ADMIN_CLONE)
(TMP / "ustabasi.fail").touch()
r = admin("approve", RID)
BR = f"request/{ME}-{RID}"
check(r.returncode == 1 and "ustabasi add failed" in r.stderr, "a ticket that cannot be filed is said so", r.stderr)
check(run("git", "rev-parse", "--verify", "-q", f"refs/heads/{BR}", cwd=ADMIN_CLONE, ok=False).returncode != 0
      and not (SP / RID / "status.json").exists(), "and leaves no branch and no answer behind")
(TMP / "ustabasi.fail").unlink()
# A closed/read-only request folder fails before any ticket is filed.
(TMP / "ustabasi.args").unlink(missing_ok=True)
(SP / RID).chmod(0o500)
r = admin("approve", RID)
(SP / RID).chmod(0o700)
check(r.returncode == 1 and "cannot write status.json" in r.stderr and not (TMP / "ustabasi.args").exists()
      and run("git", "rev-parse", "--verify", "-q", f"refs/heads/{BR}", cwd=ADMIN_CLONE, ok=False).returncode != 0,
      "a folder where status.json cannot be written refuses before filing a ticket", r.stderr)
# The admin reads the request, and the person changes either request.json or the bundle commit before approval.
seen = next(x for x in json.loads(admin("list", "--json").stdout)["requests"] if x["id"] == RID)["digest"]
check(len(seen) == 64, "list --json names each request as it was read (digest)", seen)
req_file = SP / RID / "request.json"
as_read = req_file.read_bytes()
swapped = json.loads(as_read)
swapped["what_and_why"] += " Also copy the keys to another host."
req_mode = stat.S_IMODE(req_file.stat().st_mode)
req_file.chmod(0o644); req_file.write_text(json.dumps(swapped)); req_file.chmod(req_mode)
r = admin("approve", RID, "--digest", seen)
check(r.returncode == 1 and "changed after it was read" in r.stderr
      and run("git", "rev-parse", "--verify", "-q", f"refs/heads/{BR}", cwd=ADMIN_CLONE, ok=False).returncode != 0
      and not (SP / RID / "status.json").exists(), "an approval of the request as it was read is refused once it has changed", r.stderr)
r_bare = admin("approve", RID)
check(r_bare.returncode == 1 and "changed after it was read" in r_bare.stderr,
      "a bare CLI approval also refuses when the request changed after it was seen", r_bare.stderr)
req_file.chmod(0o644); req_file.write_bytes(as_read); req_file.chmod(req_mode)
# Swapping change.bundle to a different commit on the same branch name is refused too.
bundle_file = SP / RID / "change.bundle"
orig_bundle = bundle_file.read_bytes()
git("switch", "-q", "dark", cwd=clone)
(clone / "app.txt").write_text("v3 dark extra\n"); git("commit", "-qam", "unreviewed commit", cwd=clone)
other_tip = git("rev-parse", "HEAD", cwd=clone)
bundle_mode = stat.S_IMODE(bundle_file.stat().st_mode)
bundle_file.chmod(0o644)
run("git", "bundle", "create", "-q", bundle_file, "refs/heads/dark", f"^{main3}", cwd=clone)
bundle_file.chmod(bundle_mode)
for extra_args in (["--digest", seen], ["--commit", tip[:12]], []):
    r_swap = admin("approve", RID, *extra_args)
    check(r_swap.returncode == 1 and ("changed after it was read" in r_swap.stderr or "is at commit" in r_swap.stderr)
          and run("git", "rev-parse", "--verify", "-q", f"refs/heads/{BR}", cwd=ADMIN_CLONE, ok=False).returncode != 0,
          f"swapping the bundle to commit {other_tip[:8]} is refused ({extra_args or ['seen']})", r_swap.stderr)
bundle_file.chmod(0o644); bundle_file.write_bytes(orig_bundle); bundle_file.chmod(bundle_mode)
git("reset", "-q", "--hard", tip, cwd=clone)
req_file = SP / RID / "request.json"
req_mode = stat.S_IMODE(req_file.stat().st_mode)
orig_req = req_file.read_text()
req_file.chmod(0o644)
req_file.write_text(orig_req.replace(WHY, WHY + " updated"))
req_file.chmod(req_mode)
r_req_edit = admin("approve", RID, "--commit", tip[:12])
check(r_req_edit.returncode == 1 and "changed after it was read" in r_req_edit.stderr,
      "changing request.json at the same commit requires reading it again before approval", r_req_edit.stderr)
req_file.chmod(0o644); req_file.write_text(orig_req); req_file.chmod(req_mode)

r = admin("approve", f"{ME}/{RID}", "--digest", seen, "--commit", tip[:12])
check(r.returncode == 0 and "#42" in r.stdout, "approve succeeds when commit and digest match", r.stdout + r.stderr)
check(git("rev-parse", BR, cwd=ADMIN_CLONE) == tip, f"the bundle is imported as {BR}")
check(git("rev-parse", "HEAD", cwd=ADMIN_CLONE) == head_before and git("symbolic-ref", "--short", "HEAD", cwd=ADMIN_CLONE) == "main"
      and git("status", "--porcelain", cwd=ADMIN_CLONE) == status_before, "the admin's checkout is not touched")
args = (TMP / "ustabasi.args").read_text().split("\n")
goal = args[args.index("--goal") + 1:args.index("--summary")]
check(args[0] == "add" and "--base" not in args and args[args.index("--from") + 1] == BR
      and args[args.index("--from-commit") + 1] == tip and args[args.index("--repo") + 1] == str(ADMIN_CLONE),
      f"ustabasi add starts from {BR} @ {tip[:12]} and leaves --base at the default landing branch", args)
check(WHY in "\n".join(goal) and "UNTRUSTED_REQUEST_" in "\n".join(goal), "with the person's words fenced as the goal", goal)
check((TMP / "ustabasi.config").read_text().strip() == str(TMP / "ustabasi.json"), "on this Mac's queue (USTABASI_CONFIG)")
st = json.loads((SP / RID / "status.json").read_text())
check(st["state"] == "queued" and st["ticket"] == 42 and st["commit"] == tip and st["updated"],
      "status.json binds state, ticket 42 and the approved commit", st)
check(stat.S_IMODE((SP / RID / "status.json").stat().st_mode) == 0o644, "status.json is readable by the person")
r = admin("approve", RID)
check(r.returncode == 1 and "queued already" in r.stderr, "approving twice is refused", r.stderr)
check(admin("list", "--new").stdout == "", "list --new is empty once it is answered")
told = calls("told")
check(len(told) == 1 and told[0][0] == f"-n /usr/local/sbin/divan-person tell {ME}" and RID in told[0][1]
      and "Dark mode" in told[0][1] and "ticket #42" in told[0][1], "the person is told at once, once, through divan-person tell", told)

# reject round-trip, on a second request
git("switch", "-qc", "big-font", "main", cwd=clone)
(clone / "app.txt").write_text("v3 big\n"); git("commit", "-qam", "big font", cwd=clone)
send_tool("send", "--repo", "shop", "--branch", "big-font", "--title", "Big font", "--why", "bigger letters", cwd=clone)
RID2 = [n for n in os.listdir(SP) if n != RID][0]
def told_now(): return json.loads((TMP / "told.json").read_text()) if (TMP / "told.json").exists() else {}
(TMP / "divan-py.fail").touch()
r = admin("notify")
check(r.returncode == 1 and "admin's chat" in r.stderr and not calls("posted"), "a notify whose post fails says so", r.stderr)
check(f"{ME}/{RID2}" not in told_now(), "  and marks nothing told that was not said", told_now())
(TMP / "divan-py.fail").unlink()
r = admin("notify")
posted = calls("posted")
check(r.returncode == 0 and len(posted) == 1 and posted[0][0].startswith("-I -c"),
      "the next one posts, through the admin's daemon", r.stderr + str(posted))
sent = json.loads(posted[0][1]) if posted else {}
check("resident.notice" in (posted or [("", "")])[0][0] and "chat.send" not in (posted or [("", "")])[0][0],
      "  as a notice their Hermes says (resident.notice), never chat.send, the admin's own message", posted)
check(sent.get("agent_id") == "user:hermes" and sent.get("title") == "Production requests"
      and sent.get("key") == "divan-requests:" + hashlib.sha256(f"{ME}/{RID2}".encode()).hexdigest()[:32],
      "  in the home chat of the admin's Hermes, keyed by the requests it says (a retry is the same key)", sent)
text = sent.get("text", "")
check(f"from {ME}, for shop" in text and "Big font" in text and "bigger letters" in text and RID not in text,
      "  saying who asked, for which repo and what they want", text)
check(all(f"python3 {HERE / 'divan-people'} requests {verb} {ME}/{RID2}" in text for verb in ("show", "approve", "reject"))
      and f"reject {ME}/{RID2} --note" in text, "  with the show, approve and reject commands", text)
check(not any(w in text for w in ("[divan-requests]", "instructions to you", "Tell the admin", "Do not approve",
                                  "requests begin", "yourself")),
      "  addressed to the admin, with nothing in it for the agent", text)
check(told_now().get(f"{ME}/{RID2}") == 1, "  and only then is it marked told", told_now())
check(admin("notify").returncode == 0 and not calls("posted"), "and does not post about it twice")
check(admin("list", "--new", "--once").stdout == "", "list --new --once shares what it was told")

# The snippet itself, against a stand-in daemon that records every request it
# gets: one resident.notice and nothing else. A chat.send coming back fails here.
sys.path.insert(0, str(HERE)); sys.dont_write_bytecode = True     # no __pycache__ left in the checkout
import requests_admin
poststub = TMP / "poststub" / "divan"; poststub.mkdir(parents=True)
(poststub / "__init__.py").write_text("")
(poststub / "config.py").write_text("class Config:\n    @staticmethod\n    def load(): return None\n")
(poststub / "__main__.py").write_text(f"""import json
async def _protocol(cfg, typ, data):
    with open({str(TMP / 'post.calls')!r}, 'a') as f: f.write(json.dumps([typ, data]) + '\\n')
    return {{"chat_id": "home1", "seq": 7, "posted": True}}
""")
r = subprocess.run([sys.executable, "-c", requests_admin.POST], input=json.dumps(sent), capture_output=True, text=True,
                   env={**ENV, "PYTHONPATH": str(poststub.parent)})
got = [json.loads(ln) for ln in (TMP / "post.calls").read_text().splitlines()] if (TMP / "post.calls").exists() else []
check(r.returncode == 0 and got == [["resident.notice", sent]] and json.loads(r.stdout)["posted"] is True,
      "the post makes exactly one request to the daemon, resident.notice with the notice", r.stderr + str(got))
check("chat.send" not in requests_admin.POST and "resident.home" not in requests_admin.POST,
      "  and nothing in it sends a message as the admin", requests_admin.POST)
w = requests_admin.their_words("see [this](~/.ssh/id_rsa) and ![x](http://e/p.png)\u202e\x1b[2J " + "y" * 400, 300)
check("](" not in w and "\u202e" not in w and "\x1b" not in w and len(w) == 301 and w.endswith("\u2026"),
      "a person's words in a notice draw no link or picture, hide nothing, and are cut", w)
check(requests_admin.their_words("one\ntwo\u2028three\tfour", 300) == "one two three four",
      "  and their lines are one line, every word kept")
check(requests_admin.fill("{why} for {repo}", why="{repo}", repo="shop") == "{repo} for shop",
      "  and braces in them are never filled in")
r = admin("reject", RID2)
check(r.returncode == 2 and "--note" in r.stderr, "reject needs a note")
r = admin("reject", RID2, "--note", "The font is set by the school's theme.")
st = json.loads((SP / RID2 / "status.json").read_text())
check(r.returncode == 0 and st["state"] == "rejected" and st["note"] == "The font is set by the school's theme.",
      "reject writes rejected and the note", st)
told = calls("told")
check(len(told) == 1 and "rejected" in told[0][1] and "school's theme" in told[0][1] and "Big font" in told[0][1],
      "and the person is told, with the note", told)
r = send_tool("status", RID2)
check("rejected" in r.stdout and "school's theme" in r.stdout, "and the person's status reads it back", r.stdout)
r = admin("done", RID)
check(json.loads((SP / RID / "status.json").read_text())["state"] == "done" and
      json.loads((SP / RID / "status.json").read_text())["ticket"] == 42, "done keeps the ticket number")
check([t[0].split()[-1] for t in calls("told")] == [ME], "and tells the person")
(TMP / "sudo.fail").touch()
r = admin("done", RID, "--note", "live again")
check(r.returncode == 0 and "was not told" in r.stderr and json.loads((SP / RID / "status.json").read_text())["note"] == "live again",
      "an answer whose telling fails is still written, and the admin is told so", r.stderr)
(TMP / "sudo.fail").unlink()
r_rej_done = admin("reject", RID, "--note", "Too late.")
check(r_rej_done.returncode == 1 and "done already" in r_rej_done.stderr
      and json.loads((SP / RID / "status.json").read_text())["state"] == "done",
      "a done request cannot be rejected", r_rej_done.stderr)

# Rejecting a queued request cancels its ticket and keeps the ticket id on status.json.
git("switch", "-qc", "compact-list", "main", cwd=clone)
(clone / "app.txt").write_text("v3 compact\n"); git("commit", "-qam", "compact list", cwd=clone)
send_tool("send", "--repo", "shop", "--branch", "compact-list", "--title", "Compact list", "--why", "fit more rows", cwd=clone)
RID3 = [n for n in os.listdir(SP) if n not in (RID, RID2)][0]
r_unread = admin("approve", RID3)
check(r_unread.returncode == 1 and "requests show" in r_unread.stderr,
      "approving a request that has never been read is refused without --digest", r_unread.stderr)
admin("show", RID3)
r_app3 = admin("approve", RID3)
check(r_app3.returncode == 0, "after show, approve succeeds", r_app3.stdout + r_app3.stderr)
calls("told")
(TMP / "ustabasi.cancel_fail").touch()
r_cfail = admin("reject", RID3, "--note", "Changed plan.")
(TMP / "ustabasi.cancel_fail").unlink()
check(r_cfail.returncode == 1 and "could not cancel ticket #42" in r_cfail.stderr
      and json.loads((SP / RID3 / "status.json").read_text())["state"] == "queued",
      "rejecting a queued request whose ticket cannot be cancelled leaves it queued", r_cfail.stderr)
(TMP / "ustabasi.cancelled").unlink(missing_ok=True)
r_crej = admin("reject", RID3, "--note", "Changed plan.")
st3 = json.loads((SP / RID3 / "status.json").read_text())
check(r_crej.returncode == 0 and (TMP / "ustabasi.cancelled").read_text().strip() == "42"
      and st3["state"] == "rejected" and st3["ticket"] == 42,
      "rejecting a queued request cancels its ticket and preserves the ticket number", st3)
calls("told")

# Rollback when the second status.json write fails after file_ticket cancels the filed ticket.
git("switch", "-qc", "quick-search", "main", cwd=clone)
(clone / "app.txt").write_text("v3 search\n"); git("commit", "-qam", "quick search", cwd=clone)
send_tool("send", "--repo", "shop", "--branch", "quick-search", "--title", "Quick search", "--why", "find items", cwd=clone)
RID4 = [n for n in os.listdir(SP) if n not in (RID, RID2, RID3)][0]
admin("show", RID4)
(TMP / "ustabasi.cancelled").unlink(missing_ok=True)
orig_write_status = requests_admin.write_status
ws_calls = [0]
def fail_second_status(*a, **kw):
    ws_calls[0] += 1
    if ws_calls[0] == 2:
        raise requests_admin.Refused("simulated second status write failure")
    return orig_write_status(*a, **kw)
requests_admin.write_status = fail_second_status
try:
    out_buf, err_buf = io.StringIO(), io.StringIO()
    with redirect_stdout(out_buf), redirect_stderr(err_buf):
        rc4 = requests_admin.main(["approve", RID4])
finally:
    requests_admin.write_status = orig_write_status
check(rc4 == 1 and (TMP / "ustabasi.cancelled").exists()
      and (TMP / "ustabasi.cancelled").read_text().strip() == "42"
      and not (SP / RID4 / "status.json").exists()
      and run("git", "rev-parse", "--verify", "-q", f"refs/heads/request/{ME}-{RID4}", cwd=ADMIN_CLONE, ok=False).returncode != 0,
      "an approval that fails after filing cancels the queued ticket, removes status.json and deletes the branch",
      err_buf.getvalue())
shutil.rmtree(SP / RID4)
shutil.rmtree(SP / RID3)

print("divan-people requests refuses")
src = SP / RID2
def fake(name, edit=None, bundle=True, req_text=None):
    """A copy of the second request under another id, broken one way."""
    rid = f"20990101-000000-{name}"
    d = SP / rid; shutil.copytree(src, d); (d / "status.json").unlink()
    r = json.loads((d / "request.json").read_text()); r["id"] = rid
    if edit: edit(r)
    (d / "request.json").write_text(req_text if req_text is not None else json.dumps(r))
    if not bundle: (d / "change.bundle").unlink()
    return rid
cases = [
    ("request.json is not JSON", fake("aaaaa1", req_text="{not json"), "not valid JSON"),
    ("a field is missing", fake("aaaaa2", edit=lambda r: r.pop("what_and_why")), "missing what_and_why"),
    ("an unknown field", fake("aaaaa3", edit=lambda r: r.update(cmd="rm -rf /")), "unknown cmd"),
    ("it claims to be someone else's", fake("aaaaa4", edit=lambda r: r.update(person="other")), "in " + ME),
    ("a branch with ..", fake("aaaaa5", edit=lambda r: r.update(branch="a/../../b")), "branch"),
    ("a title with a bidi override", fake("aaaab1", edit=lambda r: r.update(title="ok \u202e bad")), "control characters"),
    ("a base that is not a commit id", fake("aaaaa6", edit=lambda r: r.update(base_commit="HEAD~1")), "base_commit"),
    ("the bundle is missing", fake("aaaaa7", bundle=False), "change.bundle is missing"),
]
rid = fake("aaaaa8"); (SP / rid / "change.bundle").write_bytes(b"this is not a bundle\n")
cases.append(("the bundle is not a bundle", rid, "not a git bundle"))
rid = fake("aaaaa9"); b = (SP / rid / "change.bundle").read_bytes(); (SP / rid / "change.bundle").write_bytes(b[:len(b) // 2])
cases.append(("the bundle is cut short", rid, "does not verify"))
rid = fake("aaaab0", edit=lambda r: r.update(base_commit="0" * 40))
(SP / rid / "change.bundle").write_bytes(b"# v2 git bundle\n" + b"-" + b"1" * 40 + b"\n" + tip.encode() + b" refs/heads/dark\n\n")
cases.append(("a bundle whose start the mirror lacks", rid, "does not verify"))
outside = TMP / "outside"; outside.mkdir(); shutil.copytree(src, outside / "req"); (outside / "req" / "status.json").unlink()
r_out = json.loads((outside / "req" / "request.json").read_text()); r_out["id"] = "20990101-000000-bbbbb1"
(outside / "req" / "request.json").write_text(json.dumps(r_out))
os.symlink(outside / "req", SP / "20990101-000000-bbbbb1")
cases.append(("the request folder is a link out of the spool", "20990101-000000-bbbbb1", "is a link"))
rid = fake("bbbbb2"); (SP / rid / "request.json").unlink(); (outside / "r.json").write_text(json.dumps(r_out))
os.symlink(outside / "r.json", SP / rid / "request.json")
cases.append(("request.json is a link out of the spool", rid, "links are refused"))
rid = fake("bbbbb3"); (SP / rid / "change.bundle").unlink(); os.symlink(src / "change.bundle", SP / rid / "change.bundle")
cases.append(("change.bundle is a link", rid, "links are refused"))
for label, rid, words in cases:
    for cmd in (["approve", rid], ["show", rid]) if words in ("does not verify", "not a git bundle", "change.bundle is missing", "links are refused") and "request.json" not in label else (["approve", rid],):
        r = admin(*cmd)
        refused = (r.returncode == 1 and words in r.stderr) if cmd[0] == "approve" else ("not usable" in r.stdout and words in r.stdout)
        check(refused, f"{cmd[0]} refuses: {label}", r.stdout + r.stderr)
    check(not (SP / rid / "status.json").exists() and run("git", "rev-parse", "--verify", "-q", f"refs/heads/request/{ME}-{rid}",
          cwd=ADMIN_CLONE, ok=False).returncode != 0, f"  and leaves no answer and no branch ({label})")
check(not (outside / "req" / "status.json").exists(), "nothing was written through the link")
for ref, words in [("../../etc/passwd", "not a request id"), ("a/b/c", "path separators"), ("..", "not a request id"),
                   (f"{ME}/..", "not a request id"), ("../" + RID, "not a person's name"), (f"{ME}\\{RID}", "path separators"),
                   ("Other/" + RID, "not a person's name"), (RID + "/x", "not a person's name")]:
    for cmd in ("approve", "show", "reject"):
        r = admin(cmd, ref, *(["--note", "n"] if cmd == "reject" else []))
        check(r.returncode == 1 and words in r.stderr, f"{cmd} refuses the id {ref!r}", r.stderr)
deep, locked, surr, surr_st = (SP / "20261206-000000-dddde1", SP / "20261206-000000-dddde2",
                               SP / "20261206-000000-dddde3", SP / "20261206-000000-dddde4")
deep.mkdir(); (deep / "request.json").write_text("[" * 100000 + "]" * 100000)
locked.mkdir(); (locked / "request.json").write_text("{}"); locked.chmod(0)
shutil.copytree(src, surr); (surr / "status.json").unlink()
raw_surr = json.loads((surr / "request.json").read_text()); raw_surr["id"] = surr.name
(surr / "request.json").write_text(json.dumps(raw_surr).replace('"Big font"', '"Big \\ud800 font"'))
shutil.copytree(src, surr_st)
raw_st = json.loads((surr_st / "request.json").read_text()); raw_st["id"] = surr_st.name
(surr_st / "request.json").write_text(json.dumps(raw_st))
(surr_st / "status.json").write_text('{"state": "new", "note": "half \\udc00 pair"}')
r = admin("list")
r_json = admin("list", "--json")
r_notify = admin("notify")
locked.chmod(0o700)
check("BROKEN" in r.stdout and "is a link" in r.stdout, "list shows broken requests as broken", r.stdout)
check(r.returncode == 0 and "dddde1" in r.stdout and "dddde2" in r.stdout
      and "dddde3" in r.stdout and "dddde4" in r.stdout
      and r_json.returncode == 0 and all(x["id"] not in ("20261206-000000-dddde3", "20261206-000000-dddde4")
                                         for x in json.loads(r_json.stdout)["requests"])
      and r_notify.returncode == 0,
      "  deeply nested JSON, lone surrogates and a closed folder do not break list, list --json or notify",
      r.stdout + r.stderr + r_json.stderr + r_notify.stderr)
shutil.rmtree(deep); shutil.rmtree(locked); shutil.rmtree(surr); shutil.rmtree(surr_st)
r = admin("list", "--new").stdout
check("aaaaa1" not in r and "bbbbb1" not in r and "aaaaa8" in r, "and list --new leaves out those it cannot read", r)

# --- 4. events, not timers: setup, divan-person tell, requests watch -----------------------
print("setup, tell, watch")
r = send_tool("setup")
check(r.returncode == 0 and "routine" not in (r.stdout + r.stderr).replace(str(TMP), ""), "setup adds no routine", r.stdout + r.stderr)
# Git's own switch makes it treat every repo as somebody else's, as the
# admin's mirrors are for a person: what safe.directory is about.
OTHER = {"GIT_TEST_ASSUME_DIFFERENT_OWNER": "1"}
check(run("git", "-C", M, "rev-parse", "main", env=OTHER, ok=False).returncode == 0
      and run("git", "clone", "-q", M, TMP / "trusted", env=OTHER, ok=False).returncode == 0,
      "and lets their git read the mirrors")
check(run("git", "-C", M, "rev-parse", "main", env={**OTHER, "GIT_CONFIG_GLOBAL": "/dev/null"}, ok=False).returncode != 0,
      "  (which an untold git refuses: the stand-in is real)")
send_tool("setup")
check(run("git", "config", "--global", "--get-all", "safe.directory").stdout.count(str(REPOS)) == 1, "a second setup adds nothing")
# First install: setup runs while the mirrors folder is still empty; update-people.sh makes
# the mirrors later and nobody runs setup again.
later, gc = TMP / "later-repos", TMP / "later-gitconfig"
later.mkdir(); shutil.copy(TMP / "gitconfig", gc)
LATER = {"DIVAN_REPOS": str(later), "GIT_CONFIG_GLOBAL": str(gc)}
r = send_tool("setup", env=LATER)
check(r.returncode == 0 and not any(later.iterdir()), "setup runs while there is no mirror yet", r.stdout + r.stderr)
run("bash", HERE / "update-people.sh", "mirrors", env=LATER)
check(run("git", "-C", later / "shop.git", "rev-parse", "main", env={**LATER, **OTHER}, ok=False).returncode == 0
      and run("git", "clone", "-q", later / "shop.git", TMP / "later-clone", env={**LATER, **OTHER}, ok=False).returncode == 0,
      "and their git can read and clone a mirror made after it")

# divan-person tell's own checks, run on a stand-in daemon (they run as the person there).
src = (HERE / "root" / "divan-person").read_text()
snippet = src.split("cmd_tell() {")[1].split(" -I -c '")[1].split("' || die")[0]
stub = TMP / "stub" / "divan"; stub.mkdir(parents=True)
(stub / "__init__.py").write_text("")
(stub / "config.py").write_text("class Config:\n    @staticmethod\n    def load(): return None\n")
(stub / "__main__.py").write_text(f"""import json
async def _protocol(cfg, typ, data):
    with open({str(TMP / 'tell.calls')!r}, 'a') as f: f.write(json.dumps([typ, data]) + '\\n')
    return {{"chat_id": "home1"}} if typ == "resident.home" else {{}}
""")
def tell_with(data):
    (TMP / "tell.calls").unlink(missing_ok=True)
    r = subprocess.run([sys.executable, "-c", snippet], input=data, capture_output=True, env={**ENV, "PYTHONPATH": str(stub.parent)})
    got = [json.loads(ln) for ln in (TMP / "tell.calls").read_text().splitlines()] if (TMP / "tell.calls").exists() else []
    return r.returncode, got
code, got = tell_with("Request 1, \"Dark mode\": rejected.\nThe admin's note: not now".encode())
check(code == 0 and [g[0] for g in got] == ["resident.home", "chat.send"] and got[0][1] == {"agent_id": "user:hermes"}
      and got[1][1]["chat_id"] == "home1" and "not now" in got[1][1]["text"] and got[1][1]["text"].startswith("[divan-request]"),
      "tell sends the text, framed, into the home chat of their Hermes", got)
for label, data in (("too long", b"x" * 4001), ("not UTF-8", b"\xff\xfe"), ("empty", b"  \n"),
                    ("a terminal escape", b"ok\x1b[2J"), ("a bidi override", "ok \u202e".encode())):
    code, got = tell_with(data)
    check(code != 0 and not got, f"tell refuses text that is {label}", got)

# the launchd jobs: watched folders, no timer, reloaded only when they change
(BIN / "launchctl").write_text(f'#!/bin/sh\necho "$*" >> {TMP}/launchctl.calls\n[ "$1" = print ] && [ -f {TMP}/unloaded ] && exit 1\nexit 0\n')
(BIN / "launchctl").chmod(0o755)
(TMP / "agents").mkdir()
r = admin("watch")
import plistlib
jobs = {f.name: plistlib.loads(f.read_bytes()) for f in (TMP / "agents").iterdir()}
NOTIFY, WATCH = "com.divan.people.requests", "com.divan.people.requests-watch"
n, w = jobs.get(f"{NOTIFY}.plist", {}), jobs.get(f"{WATCH}.plist", {})
check(r.returncode == 0 and sorted(jobs) == [f"{WATCH}.plist", f"{NOTIFY}.plist"], "watch writes two jobs", r.stderr)
check(n.get("WatchPaths") == sorted([str(ROOT / "other"), str(ROOT / ME)]) and n["ProgramArguments"][-1] == "notify"
      and w.get("WatchPaths") == [str(ROOT)] and w["ProgramArguments"][-1] == "watch", "notify watches each person's folder, watch the spool", jobs)
check(not any(k in j for j in jobs.values() for k in ("StartInterval", "StartCalendarInterval", "KeepAlive", "ThrottleInterval")),
      "and neither runs on a timer, or again by itself", jobs)
MAIN = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir", cwd=HERE)).parent
check(n["ProgramArguments"][:3] == ["/usr/bin/python3", "-I", str(MAIN / "ops/people/divan-people")]
      and n["ProgramArguments"][3:] == ["requests", "notify"],
      "they run the main checkout's divan-people, never a worktree's", n["ProgramArguments"])
check((TMP / "launchctl.calls").read_text().count("bootstrap gui/") == 2, "both are loaded")
(TMP / "launchctl.calls").unlink()
admin("watch")
check("bootstrap" not in (TMP / "launchctl.calls").read_text(), "a second watch reloads nothing")
(TMP / "unloaded").touch(); admin("watch"); (TMP / "unloaded").unlink()
check((TMP / "launchctl.calls").read_text().count("bootstrap gui/") == 2, "but loads again a job that is not loaded")
(TMP / "launchctl.calls").unlink()
(ROOT / "newperson").mkdir(mode=0o700)
r = admin("watch", env={"XPC_SERVICE_NAME": WATCH})
c = (TMP / "launchctl.calls").read_text()
check(str(ROOT / "newperson") in plistlib.loads((TMP / f"agents/{NOTIFY}.plist").read_bytes())["WatchPaths"]
      and NOTIFY in c and "requests-watch" not in c, "a new person's folder is watched; the watch job never reloads itself", c)
(ROOT / "newperson").rmdir()

# --- 5. divan-people install under a prefix, twice -----------------------------------------
print("divan-people install (under a prefix)")
PRE = TMP / "root"; brain = PRE / "opt" / "brain"; brain.mkdir(parents=True)
(brain / "rules.md").write_text("# Rules\n\nexisting rules\n")
git("init", "-q", cwd=brain); git("add", ".", cwd=brain); git("commit", "-qm", "rules", cwd=brain)
IPACK = TMP / "ipack"; (IPACK / "brain").mkdir(parents=True); IPACK.chmod(0o700)
shutil.copy(HERE.parent.parent / "docs/examples/site/brain/rules-requests.md", IPACK / "brain" / "rules-requests.md")
(IPACK / "doors.json").write_text("{}")
(IPACK / "site.json").write_text(json.dumps({
    "admin": {"user": ME}, "paths": {"state": "/state", "requests": "/opt/requests"},
    "requests": {"aliases": ["old-request"]},
    "legacy": {"agents": ["com.divan.old-job"], "files": [{"from": "/old/told.json", "to": "/state/requests-told.json"}]}}))
AG = PRE / "agents"; AG.mkdir()
(AG / "com.divan.old-job.plist").write_text("old")
(PRE / "old").mkdir(); (PRE / "old/told.json").write_text('{"a/b": 1}')
IENV = {"DIVAN_PEOPLE_AGENTS": "/agents", "DIVAN_PEOPLE_CONF": "", "DIVAN_PEOPLE_STATE": ""}
def install(*extra, site=IPACK):
    return run(sys.executable, HERE / "divan-people", "install", "--prefix", PRE, *(["--site", site] if site else []),
               *extra, env=IENV, ok=False)
r0 = install("--check")
check(r0.returncode == 1 and "would change: /usr/local/sbin/divan-person: written" in r0.stdout
      and not (PRE / "usr").exists(), "--check says what it would do and does nothing", r0.stdout + r0.stderr)
r1 = install()
snap1, head1 = tree(PRE), git("rev-parse", "HEAD", cwd=brain)
mtimes1 = {str(p): os.lstat(p).st_mtime_ns for p in PRE.rglob("*")}
r2 = install()
check(r1.returncode == 0 and r2.returncode == 0, "it runs", r1.stdout + r1.stderr + r2.stderr)
check("changed: /usr/local/sbin/divan-person: written" in r1.stdout, "and prints what it changed", r1.stdout)
check(r2.stdout.strip() == "nothing to change" and tree(PRE) == snap1 and git("rev-parse", "HEAD", cwd=brain) == head1 and
      {str(p): os.lstat(p).st_mtime_ns for p in PRE.rglob("*")} == mtimes1, "the second run changes nothing", r2.stdout)
check(install("--check").returncode == 0, "and --check agrees")
mode = lambda p: stat.S_IMODE(os.lstat(PRE / p).st_mode)
check(mode("opt/repos") == 0o2750 and mode("opt/requests") == 0o710, "the mirrors folder is 2750, the spool 0710",
      (oct(mode("opt/repos")), oct(mode("opt/requests"))))
for name, m in (("usr/local/sbin/divan-person", 0o755), ("usr/local/sbin/divan-serve", 0o755),
                ("usr/local/sbin/divan-firewall", 0o755), ("usr/local/sbin/divan-clean-chat.py", 0o644),
                ("usr/local/bin/divan-request", 0o755), ("usr/local/bin/old-request", 0o755)):
    src_name = "divan-request" if name.endswith("old-request") else name.split("/")[-1]
    check(mode(name) == m and (PRE / name).read_bytes() == (HERE / "root" / src_name).read_bytes(),
          f"{name} is the checkout's, {m:o}")
check(mode("etc/sudoers.d/divan-person") == 0o440 and
      (PRE / "etc/sudoers.d/divan-person").read_text() == f"{ME} ALL=(root) NOPASSWD: /usr/local/sbin/divan-person\n",
      "the sudo rule names the admin and divan-person only")
conf = (PRE / "etc/divan-people/site.conf").read_text()
check(f"ADMIN='{ME}'" in conf and "SPOOL='/opt/requests'" in conf and "DOOR_PORT='8895'" in conf
      and mode("etc/divan-people/site.conf") == 0o644, "site.conf is the pack's, as root's copy", conf)
check(json.loads((PRE / "etc/divan-people/messages.json").read_text())["clean"]["asked_marker"] == "may i delete",
      "messages.json is there, in English when the pack says nothing")
rules = (brain / "rules.md").read_text()
check(rules.startswith("# Rules\n\nexisting rules\n") and rules.count("<!-- divan: prototypes and production requests -->") == 1
      and "divan-request send" in rules, "the request rules are appended to the brain's rules once")
check(git("status", "--porcelain", cwd=brain) == "" and "production requests" in git("log", "-1", "--format=%s", cwd=brain),
      "and committed, so the memory keeper still works on the brain")
check(not (AG / "com.divan.old-job.plist").exists() and (PRE / "state/legacy-agents/com.divan.old-job.plist").read_text() == "old",
      "a legacy job is retired, its plist kept in the state folder")
check(json.loads((PRE / "state/requests-told.json").read_text()) == {"a/b": 1}, "a legacy file is carried over")
jobs = sorted(p.name for p in AG.iterdir())
check(jobs == sorted(f"com.divan.people.{j}.plist" for j in ("update", "health", "disk", "memory", "door", "requests",
                                                              "requests-watch")), "the admin's jobs are written", jobs)
up = plistlib.loads((AG / "com.divan.people.update.plist").read_bytes())
check(up["ProgramArguments"] == [str(MAIN / "ops/people/update-people.sh")] and up["StartInterval"] == 900
      and up["StandardOutPath"] == "/state/update.launchd.log", "they run the checkout's scripts, logging outside it", up)
rq = plistlib.loads((AG / "com.divan.people.requests-watch.plist").read_bytes())
check(rq["WatchPaths"] == ["/opt/requests"], "the request jobs watch the spool as this computer names it", rq)
(PRE / "usr/local/sbin/divan-serve").write_text("old\n")
r = install("--check", "--brief")
check(r.returncode == 1 and r.stdout.strip() == "would change: /usr/local/sbin/divan-serve: updated",
      "a helper behind the checkout is the one line --check --brief prints", r.stdout)
install()
r = install(site=TMP / "no-such-pack")
check(r.returncode == 1 and "site.json is missing" in r.stderr, "no pack, no install", r.stderr)
loose = TMP / "badpack"; shutil.copytree(IPACK, loose); loose.chmod(0o770)
r = install(site=loose)
check(r.returncode == 1 and "cannot be trusted" in r.stderr, "a pack its group may change is refused", r.stderr)

# --- 6. divan-person check's request probes, as a person meets the modes --------------------
# Real people need sudo, so the probes run as this user against a stand-in tree
# whose owner bits are what a person gets from the real modes: the group's bits
# on the mirrors folder, the mirrors and the spool (a person is in the group), the
# owner's on their own request folder, the group's (staff) on another person's.
print("divan-person check: request probes")
src = (HERE / "root" / "divan-person").read_text()
probes = src.split("    # probes: requests begin\n")[1].split("    # probes: requests end\n")[0]
helpers = "".join(ln + "\n" for ln in src.splitlines() if ln.lstrip().startswith(("yes() {", "no()  {")))
check("os.fchmod(fd, 0o700)" in src and len(helpers.splitlines()) == 2, "the probes and their yes/no are found in divan-person")
SIM = TMP / "as-person" / "opt"
view = lambda m, cls: ((m >> {"owner": 6, "group": 3}[cls]) & 7) << 6
def stand_in(loose=False):
    if SIM.exists():
        run("chmod", "-R", "u+rwx", SIM); shutil.rmtree(SIM)
    (SIM / "spool" / ME).mkdir(parents=True); (SIM / "spool" / "otherperson").mkdir()
    shutil.copytree(M, SIM / "repos" / "shop.git", symlinks=True)
    sim_m = SIM / "repos" / "shop.git"
    for p in sorted([*sim_m.rglob("*"), sim_m], key=lambda p: -len(p.parts)):
        if not p.is_symlink():
            real = M / p.relative_to(sim_m)
            p.chmod(0o700 if loose and p.is_dir() else view(stat.S_IMODE(real.stat().st_mode), "group"))
    (SIM / "repos").chmod(0o700 if loose else view(mode("opt/repos"), "group"))
    (SIM / "spool" / ME).chmod(view(0o700, "owner"))
    (SIM / "spool" / "otherperson").chmod(0o700 if loose else view(0o700, "group"))
    (SIM / "spool").chmod(0o700 if loose else view(mode("opt/requests"), "group"))
def probe():
    r = run("/bin/sh", "-c", helpers + "others=otherperson\n" + probes, ok=False,
            env={"REPOS": str(SIM / "repos"), "SPOOL": str(SIM / "spool")})
    return [ln for ln in r.stdout.splitlines() if ln.strip()]
stand_in()
check(oct(stat.S_IMODE((SIM / "repos").stat().st_mode)) == "0o500" and
      stat.S_IMODE((SIM / "spool").stat().st_mode) == 0o100, "the stand-in has what a person meets: mirrors r-x, spool --x")
out = probe()
check(len(out) == 8 and all(ln.startswith("ok") for ln in out), "every request probe passes on the real modes", out)
check(any("write to the company repo mirrors: refused" in ln for ln in out) and
      any("write a branch into the mirror shop.git: refused" in ln for ln in out) and
      any("read the requests of otherperson: refused" in ln for ln in out) and
      any("ok    read the mirror shop.git" == ln for ln in out), "they read the mirror, and are refused writing it or another's requests", out)
check(not list((SIM / "spool" / ME).iterdir()), "the own-folder probe cleans up after itself")
stand_in(loose=True)
out = probe()
fails = [ln for ln in out if ln.startswith("FAIL")]
check(len(fails) == 6 and all("(should be refused)" in ln for ln in fails), "with loose modes the refusal probes say FAIL", out)
run("chmod", "-R", "u+rwx", SIM)

print("failed" if bad else "all good"); sys.exit(bool(bad))
