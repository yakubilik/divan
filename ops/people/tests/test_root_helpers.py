#!/usr/bin/env python3
"""The root helpers' own logic, without root: divan-person's port allocation
(a daemon owns its port and port + 1, where its board gateway listens) and its
`account` command, the firewall rules divan-firewall writes for a person, divan-serve's DIVAN_KEYCHAIN,
chrome-bin's DevTools range, and the site pack's checks. The scripts are
sourced or run as this user, with stand-ins for what only root may touch.
Temp folders only; no sudo, no launchctl, no pfctl."""
import json, os, shutil, stat, subprocess, sys, tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent          # ops/people
ROOT_HELPERS = HERE / "root"
sys.path.insert(0, str(HERE))
import sitepack  # noqa: E402

TMP = Path(tempfile.mkdtemp(prefix="divan-root-helpers-")).resolve()
__import__("atexit").register(shutil.rmtree, TMP, True)
ME = __import__("pwd").getpwuid(os.getuid()).pw_name
MYGROUP = __import__("grp").getgrgid(os.getgid()).gr_name

bad = 0
def check(ok, label, detail=""):
    global bad; bad += not ok
    print(("  ok    " if ok else "  FAIL  ") + label + ("" if ok else f"  -- {detail}"))

def bash(script, env=None):
    return subprocess.run(["/bin/bash", "-c", script], capture_output=True, text=True,
                          env={**os.environ, **(env or {})})

# --- divan-person: a port and the one after it ------------------------------------------
print("divan-person: ports")
LIB = f'source "{ROOT_HELPERS / "divan-person"}"; set +e\n'
def allocate(taken, listening=()):
    cases = "".join('*" -iTCP:%d "*) return 0 ;; ' % p for p in listening)
    stub = ("ports_taken() { printf '%%s\\n' %s; }\n" % " ".join(map(str, taken))
            + 'lsof() { case " $* " in %s*) return 1 ;; esac; }\n' % cases)
    return bash(LIB + stub + "FIRST_PORT=8801; LAST_PORT=8899\nfree_port")
r = allocate([])
check(r.stdout.strip() == "8801", "the first port when nobody has one", r.stdout + r.stderr)
r = allocate([8801])
check(r.stdout.strip() == "8803", "the next daemon skips 8802, the first one's board gateway", r.stdout + r.stderr)
r = allocate([8801, 8803])
check(r.stdout.strip() == "8805", "and keeps a gap after every daemon", r.stdout + r.stderr)
r = allocate([8804])
check(r.stdout.strip() == "8801", "a port whose port + 1 is free is taken", r.stdout + r.stderr)
r = allocate([8801], listening=[8804])
check(r.stdout.strip() == "8805", "a port whose port + 1 something listens on is passed over", r.stdout + r.stderr)
r = allocate([8801], listening=[8803])
check(r.stdout.strip() == "8804", "and so is one that is listened on itself", r.stdout + r.stderr)
r = bash(LIB + "ports_taken() { echo 8898; }; FIRST_PORT=8897; LAST_PORT=8898\nfree_port")
check(r.returncode != 0 and "no free port" in r.stderr, "no free pair is said so", r.stderr)
for port, clash in ((8801, True), (8802, True), (8800, True), (8803, False), (8799, False)):
    r = bash(LIB + f"ports_taken() {{ echo 8801; }}\nport_clash {port} && echo clash || echo free")
    check(r.stdout.strip() == ("clash" if clash else "free"),
          f"a chosen port {port} {'clashes' if clash else 'does not clash'} with a daemon on 8801", r.stdout + r.stderr)

# A link door each, on a site with a link domain: as far into the link range as
# the daemon's port is into the people's, so that neighbours never share one.
LINKS = "LINK_PORTS=8901:9000; LINK_DOMAIN=example.org; FIRST_PORT=8801\n"
for port, door in ((8801, "8901"), (8803, "8903"), (8806, "8906"), (8808, "8908"), (8899, "8999"),
                   (8901, ""), (8800, ""), ("x", "")):
    r = bash(LIB + LINKS + f"link_port_for {port}")
    check(r.stdout.strip() == door, f"the link door of a daemon on {port}: {door or 'none'}", r.stdout + r.stderr)
r = bash(LIB + "LINK_PORTS=8901:9000; LINK_DOMAIN=; FIRST_PORT=8801\nlink_port_for 8801")
check(r.stdout.strip() == "", "no link domain, no link door", r.stdout)
plists = TMP / "plists"; plists.mkdir()
def plist(name, port, links):
    r = bash(LIB + links + f'PLISTS="{plists}"\nhermes_ready() {{ return 1; }}\nchown() {{ :; }}\nwrite_plist {name} {port}')
    f = plists / f"com.divan.person.{name}.plist"
    get = lambda key: subprocess.run(["/usr/libexec/PlistBuddy", "-c", f"Print :EnvironmentVariables:{key}", str(f)],
                                     capture_output=True, text=True).stdout.strip()
    return r, get
r, get = plist("mira", 8803, LINKS)
check(r.returncode == 0 and get("DIVAN_PORT") == "8803" and get("DIVAN_LINK_PORT") == "8903"
      and get("DIVAN_LINK_TUNNEL") == "mira-link.example.org",
      "the launchd job carries the door and the tunnel's name to the daemon", r.stderr + get("DIVAN_LINK_PORT"))
mira_plist = plists / "com.divan.person.mira.plist"
pb = lambda key, f=mira_plist: subprocess.run(
    ["/usr/libexec/PlistBuddy", "-c", f"Print :{key}", str(f)], capture_output=True, text=True).stdout.strip()
check(pb("ProcessType") == "Interactive" and pb("SoftResourceLimits:NumberOfFiles") == "8192",
      "the launchd job runs Interactive with 8192 open files", pb("ProcessType") + " " + pb("SoftResourceLimits:NumberOfFiles"))
check(pb("StandardOutPath") == "/var/log/divan-people/mira.out.log"
      and pb("StandardErrorPath") == "/var/log/divan-people/mira.err.log",
      "launchd logs go to root's log folder, never into the person's home", pb("StandardOutPath"))
ldlogs = TMP / "launchd-logs"
r_log = bash(LIB + LINKS + f'PLISTS="{plists}"; LAUNCHD_LOGS="{ldlogs}"\nhermes_ready() {{ return 1; }}\nchown() {{ :; }}\nwrite_plist mira 8803')
check(r_log.returncode == 0 and stat.S_IMODE(ldlogs.lstat().st_mode) == 0o700,
      "the root launchd log folder is created mode 0700", r_log.stderr)
(ldlogs / "mira.err.log").symlink_to(TMP / "elsewhere")
r_sym = bash(LIB + LINKS + f'PLISTS="{plists}"; LAUNCHD_LOGS="{ldlogs}"\nhermes_ready() {{ return 1; }}\nchown() {{ :; }}\nwrite_plist mira 8803')
check(r_sym.returncode != 0 and "is a link" in r_sym.stderr,
      "write_plist refuses a symlink at a launchd log path", r_sym.stderr)
(ldlogs / "mira.err.log").unlink()
r = bash(LIB + f'PLISTS="{plists}"\nlink_of mira')
check(r.stdout.strip() == "8903", "and divan-person reads the door back from it", r.stdout + r.stderr)
r, get = plist("theo", 8805, "LINK_PORTS=; LINK_DOMAIN=; FIRST_PORT=8801\n")
check(r.returncode == 0 and get("DIVAN_PORT") == "8805" and not get("DIVAN_LINK_PORT") and not get("DIVAN_LINK_TUNNEL"),
      "a site without a link domain writes the job as before", r.stderr)

r = subprocess.run(["/bin/bash", "-c", LIB + 'SITE_CONF=$0; load_site; echo loaded', str(TMP / "missing" / "nope.conf")],
                   capture_output=True, text=True)
check(r.returncode != 0 and "not there" in r.stderr, "no site.conf, no divan-person", r.stderr)
(TMP / "etc").mkdir(); (TMP / "etc/site.conf").write_text("GROUP='x'\n")
r = subprocess.run(["/bin/bash", "-c", LIB + 'SITE_CONF=$0; load_site; echo loaded', str(TMP / "etc/site.conf")],
                   capture_output=True, text=True)
check(r.returncode != 0 and "not root's alone" in r.stderr and "loaded" not in r.stdout,
      "a site.conf root does not own is never sourced", r.stderr)
r = subprocess.run([str(ROOT_HELPERS / "divan-person"), "list"], capture_output=True, text=True)
check(r.returncode != 0 and "sudo" in r.stderr, "divan-person itself wants root", r.stderr)

# --- divan-firewall: the rules of one person --------------------------------------------
print("divan-firewall: rules")
out, inn = TMP / "out.rules", TMP / "in.rules"
r = bash(f'source "{ROOT_HELPERS / "divan-firewall"}"; person_rules 503 8803 "{out}" "{inn}"; admin_rules; tailnet_rules')
o, i = out.read_text().splitlines(), inn.read_text().splitlines()
for p in (8803, 8804):
    check(f"pass out quick on lo0 proto tcp from any to any port {p} user 503 flags S/SA no state" in o,
          f"the person may connect to {p}", o)
    check(f"pass in quick on lo0 proto tcp from any to any port {p} user 503 flags S/SA no state" in i
          and f"block return in quick on lo0 proto tcp from any to any port {p} flags S/SA" in i
          and f"pass in quick inet  proto tcp from any to 100.64.0.0/10        port {p} user 503 flags S/SA no state" in i
          and f"pass in quick inet6 proto tcp from any to fd7a:115c:a1e0::/48  port {p} user 503 flags S/SA no state" in i
          and f"block return in quick inet  proto tcp from any to 100.64.0.0/10        port {p} flags S/SA" in i
          and f"block return in quick inet6 proto tcp from any to fd7a:115c:a1e0::/48  port {p} flags S/SA" in i,
          f"and only they may listen on {p}, on loopback and on the tailnet", i)
check(not any("port 8805 " in ln for ln in o + i), "port + 2 is nobody's in particular")
check("pass out quick on lo0 proto tcp from any to any port 20300:20399 user 503 flags S/SA no state" in o
      and "block return out quick on lo0 proto tcp from any to any port 8790:8899 user 503 flags S/SA" in o,
      "their browser span is theirs, the rest of the guarded ports are not", o)
check("pass in quick on lo0 proto tcp from any to any port 8790:8899 user 501 flags S/SA no state" in r.stdout
      and "pass in quick on lo0 proto tcp from any to any port 9222:9229 user 501 flags S/SA no state" in r.stdout
      and "block return in quick on lo0 proto tcp from any to any port 9222:9229 flags S/SA" in r.stdout
      and "pass in quick inet  proto tcp from any to 100.64.0.0/10        port 8790:8899 user 501 flags S/SA no state" in r.stdout
      and "pass in quick inet6 proto tcp from any to fd7a:115c:a1e0::/48  port 8790:8899 user 501 flags S/SA no state" in r.stdout
      and "block return in quick inet  proto tcp from any to 100.64.0.0/10        port 8790:8899 flags S/SA" in r.stdout
      and "block return in quick inet6 proto tcp from any to fd7a:115c:a1e0::/48  port 8790:8899 flags S/SA" in r.stdout
      and "block return out quick inet  proto tcp from any to 100.64.0.0/10        flags S/SA user >= 502" in r.stdout,
      "the admin keeps the rest (DevTools ports included) on loopback and tailnet; people stay out of the tailnet",
      r.stdout + r.stderr)
out.unlink(); inn.unlink()
r = bash(f'source "{ROOT_HELPERS / "divan-firewall"}"; person_rules 503 "" "{out}" "{inn}"')
check(not any("port 88" in ln and "8790:8899" not in ln for ln in out.read_text().splitlines()),
      "a person with no daemon yet gets no daemon port", out.read_text())
out.unlink(); inn.unlink()
r = bash(f'source "{ROOT_HELPERS / "divan-firewall"}"; person_rules 503 8803 "{out}" "{inn}" 8903; admin_rules')
o, i = out.read_text().splitlines(), inn.read_text().splitlines()
check(not any("89" in ln.split("port ")[1][:2] for ln in o + i if "port " in ln) and "8901:9000" not in r.stdout,
      "on a site without link ports a link door is nobody's in particular", o + i)
out.unlink(); inn.unlink()
r = bash(f'source "{ROOT_HELPERS / "divan-firewall"}"; LINK_PORTS=8901:9000\n'
         f'person_rules 503 8803 "{out}" "{inn}" 8903; person_rules 504 8805 "{out}.b" "{inn}.b" 9000; admin_rules')
o, i = out.read_text().splitlines(), inn.read_text().splitlines()
for p in (8903, 8904):
    check(o.index(f"pass out quick on lo0 proto tcp from any to any port {p} user 503 flags S/SA no state")
          < o.index("block return out quick on lo0 proto tcp from any to any port 8901:9000 user 503 flags S/SA"),
          f"the person may reach their own link door's port {p}, and no other in the range", o)
    check(f"pass in quick on lo0 proto tcp from any to any port {p} user 503 flags S/SA no state" in i
          and f"block return in quick on lo0 proto tcp from any to any port {p} flags S/SA" in i
          and f"pass in quick inet  proto tcp from any to 100.64.0.0/10        port {p} user 503 flags S/SA no state" in i
          and f"block return in quick inet  proto tcp from any to 100.64.0.0/10        port {p} flags S/SA" in i,
          f"and only they may listen on {p}", i)
check("pass in quick on lo0 proto tcp from any to any port 8901:9000 user 501 flags S/SA no state" in r.stdout
      and "block return in quick on lo0 proto tcp from any to any port 8901:9000 flags S/SA" in r.stdout
      and "pass in quick inet  proto tcp from any to 100.64.0.0/10        port 8901:9000 user 501 flags S/SA no state" in r.stdout
      and "block return in quick inet  proto tcp from any to 100.64.0.0/10        port 8901:9000 flags S/SA" in r.stdout,
      "the rest of the link range is the admin's", r.stdout)
b = (TMP / "out.rules.b").read_text() + (TMP / "in.rules.b").read_text()
check("port 9000 " not in b and "port 9001 " not in b, "a door whose carrier would fall outside the range is nobody's", b)
for f in (out, inn, TMP / "out.rules.b", TMP / "in.rules.b"):
    f.unlink()

# --- the site pack, and site.conf ---------------------------------------------------------
print("site pack")
pack = TMP / "pack"; pack.mkdir(mode=0o700)
def site(over):
    (pack / "site.json").write_text(json.dumps({"admin": {"user": ME}, **over}))
    return sitepack.load(pack, Path("/checkout"))
s = site({})
v = sitepack.conf_values(s, pack)
check(v["ADMIN"] == ME and v["CHECKOUT"] == "/checkout" and v["STATE"].endswith("/.divan/people")
      and v["USTABASI"] == "/checkout/ustabasi/bin/ustabasi" and v["GUARD_PORTS"] == "8790:8899",
      "defaults fill what a pack leaves out; ~ and @checkout are resolved", v)
conf = sitepack.render_conf(v)
(TMP / "site.conf").write_text(conf)
check(sitepack.read_conf(TMP / "site.conf") == v, "site.conf reads back as written")
r = bash(f'. "{TMP / "site.conf"}"; echo "$ADMIN $FIRST_PORT $BRANCH_PREFIX"')
check(r.stdout.strip() == f"{ME} 8801 request/", "and sources in a shell to the same values", r.stdout + r.stderr)
check(sitepack.conf_values(site({"people": {"default_lang": "tr"}}), pack)["PEOPLE_DEFAULT_LANG"] == "tr"
      and v["PEOPLE_DEFAULT_LANG"] == "", "a new person's default language reaches site.conf, empty unless set")
lv = sitepack.conf_values(site({"people": {"link_domain": "example.org"}}), pack)
check(lv["LINK_DOMAIN"] == "example.org" and lv["LINK_PORTS"] == "8901:9000" and v["LINK_DOMAIN"] == ""
      and v["LINK_PORTS"] == "", "people's link doors reach site.conf only with a link domain", (lv, v))
for label, over, words in [
        ("an unknown field", {"colour": "red"}, "not a field"),
        ("a path with a quote", {"paths": {"code": "/opt/it's"}}, "plain absolute path"),
        ("a relative path", {"paths": {"repos": "opt/repos"}}, "plain absolute path"),
        ("a path with ..", {"paths": {"repos": "/opt/../etc"}}, "plain absolute path"),
        ("a port out of range", {"people": {"first_port": 80}}, "not a port"),
        ("people outside the guarded ports", {"people": {"last_port": 8950}}, "inside firewall.guard_ports"),
        ("a door outside the guarded ports", {"door": {"port": 9000}}, "door.port"),
        ("a branch prefix with no slash", {"requests": {"branch_prefix": "x"}}, "branch_prefix"),
        ("a legacy job that is not Divan's", {"legacy": {"agents": ["com.apple.thing"]}}, "legacy.agents"),
        ("a memory author with a quote", {"memory": {"author": "O'Neil"}}, "memory.author"),
        ("a group name with a space", {"people": {"group": "a b"}}, "people.group"),
        ("a language no client speaks", {"people": {"default_lang": "de"}}, "people.default_lang"),
        ("a link domain with a scheme", {"people": {"link_domain": "https://example.org"}}, "people.link_domain"),
        ("link ports inside the guarded ports", {"people": {"link_domain": "example.org"},
                                                 "firewall": {"guard_ports": "8790:8950"}}, "guard_ports"),
        ("link ports too few for the people's", {"people": {"link_domain": "example.org"},
                                                 "firewall": {"link_ports": "8901:8999"}}, "every port"),
        ("link ports on the last daemon's board gateway", {"people": {"link_domain": "example.org", "last_port": 8897},
                                                          "firewall": {"link_ports": "8898:8997"}}, "last_port + 1"),
        ("link ports over an admin door", {"people": {"link_domain": "example.org"},
                                           "admin": {"user": ME, "loopback_ports": [8950]}}, "admin's")]:
    try:
        site(over); got = ""
    except sitepack.SiteError as exc:
        got = str(exc)
    check(words in got, f"refused: {label}", got)
(pack / "site.json").write_text(json.dumps({"admin": {"user": "Not A Name"}}))
try:
    sitepack.load(pack, Path("/c")); got = ""
except sitepack.SiteError as exc:
    got = str(exc)
check("admin.user" in got, "refused: an admin that is not a user name", got)
try:
    sitepack.render_conf({"X": "a'b"}); got = ""
except sitepack.SiteError as exc:
    got = str(exc)
check("does not carry" in got, "site.conf never carries a quote")
check(sitepack.owner_only(pack, (os.getuid(), 0)) == "", "a pack only its owner may change is trusted")
pack.chmod(0o770)
check("group" in sitepack.owner_only(pack, (os.getuid(), 0)), "one its group may change is not")
pack.chmod(0o700)
(pack / "doors.json").symlink_to("/etc/hosts")
check("link" in sitepack.owner_only(pack, (os.getuid(), 0)), "nor one with a link in it")
(pack / "doors.json").unlink()
check("not to the admin" in sitepack.owner_only(pack, (0,)), "nor one somebody else owns")
r = subprocess.run([sys.executable, str(HERE / "divan-people"), "site", "--site", str(HERE.parent.parent / "docs/examples/site")],
                   capture_output=True, text=True)
check(r.returncode == 0 and "ADMIN='ada'" in r.stdout, "the example pack in docs/examples/site is a valid pack", r.stderr)
m = sitepack.messages(HERE.parent.parent / "docs/examples/site")
check(m == sitepack.MESSAGES_DEFAULT, "and its messages.json is the English words, every key")
check(sitepack.fill("{name} uses {gb} GB {x}", name="mira", gb=3) == "mira uses 3 GB {x}", "fill fills known fields only")

# --- divan-serve: DIVAN_KEYCHAIN -----------------------------------------------------------
print("divan-serve")
code = TMP / "code"; (code / "daemon/.venv/bin").mkdir(parents=True)
(code / "daemon/.venv/bin/divan").write_text('#!/bin/sh\necho "keychain=${DIVAN_KEYCHAIN:-none} args=$*"\n')
(code / "daemon/.venv/bin/divan").chmod(0o755)
(TMP / "serve.conf").write_text(f"CODE='{code}'\n")
home = TMP / "home"; (home / "Library/Keychains").mkdir(parents=True)
env = {k: v for k, v in os.environ.items() if k != "DIVAN_KEYCHAIN"}
env.update(HOME=str(home), DIVAN_PEOPLE_CONF=str(TMP / "serve.conf"))
r = subprocess.run([str(ROOT_HELPERS / "divan-serve")], capture_output=True, text=True, env=env)
check(r.stdout.strip() == "keychain=none args=serve", "no keychain file: no DIVAN_KEYCHAIN, and the daemon serves",
      r.stdout + r.stderr)
kc = home / "Library/Keychains/divan.keychain-db"; kc.write_bytes(b"")
r = subprocess.run([str(ROOT_HELPERS / "divan-serve")], capture_output=True, text=True, env=env)
check(r.stdout.strip() == f"keychain={kc} args=serve",
      "with the person's keychain file, the daemon is told its path (DIVAN_KEYCHAIN)", r.stdout + r.stderr)
check(r.stdout.count("keychain=") == 1, "and the daemon replaces the script (exec)")

# --- chrome-bin: a DevTools port inside one's own span -------------------------------------
print("chrome-bin")
app = TMP / "Chrome.app"; (app / "Contents/MacOS").mkdir(parents=True)
(app / "Contents/MacOS/Google Chrome for Testing").write_text('#!/bin/sh\necho "$*"\n')
(app / "Contents/MacOS/Google Chrome for Testing").chmod(0o755)
lo = 20000 + (os.getuid() - 500) * 100
(TMP / "chrome.conf").write_text(f"CHROME_APP='{app}'\nBROWSER_BASE='20000'\nBROWSER_SPAN='100'\nGROUP='{MYGROUP}'\n")
cenv = {**os.environ, "DIVAN_PEOPLE_CONF": str(TMP / "chrome.conf")}
chrome = lambda *a: subprocess.run([str(ROOT_HELPERS / "chrome-bin"), *a], capture_output=True, text=True, env=cenv)
r = chrome(f"--remote-debugging-port={lo + 3}", "about:blank")
check(r.returncode == 0 and f"--remote-debugging-port={lo + 3}" in r.stdout and "--use-mock-keychain" in r.stdout,
      "a port of one's own passes, and a person's browser keeps its own cookie key", r.stdout + r.stderr)
r = chrome("--remote-debugging-port=9222")
check(r.returncode == 64 and "is not yours" in r.stderr, "a port outside one's span is refused", r.stderr)
r = chrome("--remote-debugging-address=0.0.0.0")
check("--remote-debugging-address=127.0.0.1" in r.stdout, "DevTools never listens beyond loopback", r.stdout)

# --- divan-person account: a sign-in the admin shares --------------------------------------
# Its Python runs for real, as `as_person` would run it, against a stand-in
# `divan` whose `_protocol` keeps the person's daemon's accounts in a file and
# writes down every request, and the command line the snippet was given.
print("divan-person: account")
stub = TMP / "stub" / "divan"; stub.mkdir(parents=True)
(stub / "__init__.py").write_text("")
(stub / "config.py").write_text("class Config:\n    @staticmethod\n    def load():\n        return None\n")
(stub / "__main__.py").write_text("""import json, os, sys
STATE = os.environ["FAKE_STATE"]
def _load():
    return json.load(open(STATE)) if os.path.exists(STATE) else {"accounts": {}, "calls": [], "argv": []}
_st = _load(); _st["argv"].append(sys.argv[1:]); json.dump(_st, open(STATE, "w"))
async def _protocol(cfg, typ, data):
    st = _load(); st["calls"].append([typ, data]); acc = st["accounts"]; out = {}
    if typ == "account.list":
        out = {"accounts": [dict(id=k, **v) for k, v in acc.items()]}
    elif typ == "account.create":
        acc[data["account_id"]] = {"label": data["label"], "logged_in": False}
    elif typ == "account.rename":
        acc[data["account_id"]]["label"] = data["label"]
    elif typ == "account.login":
        acc.setdefault(data["account_id"], {"label": ""})["logged_in"] = data["api_key"] == "sk-ant-oat-good"
    elif typ == "account.import":
        acc[data["account_id"]]["logged_in"] = data["credentials"]["refresh_token"] == "1//good"
    elif typ == "account.delete":
        acc.pop(data["account_id"])
    json.dump(st, open(STATE, "w"))
    return out
""")
py = TMP / "acct/code/daemon/.venv/bin/python"; py.parent.mkdir(parents=True)
py.write_text(f"#!/bin/sh\nPYTHONPATH='{stub.parent}' exec '{sys.executable}' \"$@\"\n"); py.chmod(0o755)
state = TMP / "person-daemon.json"
def account(args, token="", have=None):
    """`divan-person account ME ARGS` with TOKEN on stdin, on a daemon that HAVE
    the accounts given: (result, the requests it got, its state)."""
    state.unlink(missing_ok=True)
    if have:
        state.write_text(json.dumps({"accounts": have, "calls": [], "argv": []}))
    r = subprocess.run(["/bin/bash", "-c", LIB + f'CODE="{TMP}/acct/code"\nis_person() {{ true; }}\n'
                        'as_person() { shift; "$@"; }\ncmd_account "$@"', "x", ME, *args],
                       input=token, capture_output=True, text=True, env={**os.environ, "FAKE_STATE": str(state)})
    got = json.loads(state.read_text()) if state.exists() else {"calls": [], "argv": []}
    return r, [c[0] for c in got["calls"]], got
r, calls, got = account([], "sk-ant-oat-good\n")
check(r.returncode == 0 and calls == ["account.login", "account.list"]
      and got["calls"][0][1] == {"account_id": "default-claude", "method": "api_key", "api_key": "sk-ant-oat-good"},
      "with no flag, the person's own account is signed in, as before", r.stderr + str(got))
r, calls, got = account(["--add", "claude-aa11bb", "Team token"], "sk-ant-oat-good\n")
check(r.returncode == 0 and calls == ["account.list", "account.create", "account.login", "account.list"]
      and got["calls"][1][1] == {"provider": "claude", "label": "Team token", "account_id": "claude-aa11bb"}
      and got["calls"][2][1] == {"account_id": "claude-aa11bb", "method": "api_key", "api_key": "sk-ant-oat-good"}
      and "signed in" in r.stdout,
      "--add makes account ID called LABEL and signs it in with the token on stdin", r.stdout + r.stderr + str(got))
check(got["argv"] == [["--add", "claude-aa11bb", "Team token"]], "and the token is in no command line", got["argv"])
r, calls, got = account(["--add", "gemini-cc22dd", "Ultra"], "1//good\n")
check(r.returncode == 0 and calls == ["account.list", "account.create", "account.import", "account.list"]
      and got["calls"][1][1]["provider"] == "gemini"
      and got["calls"][2][1] == {"account_id": "gemini-cc22dd",
                                 "credentials": {"refresh_token": "1//good", "token_type": "Bearer"}},
      "a gemini- ID is a Gemini account, given its Google refresh token as a copied sign-in",
      r.stdout + r.stderr + str(got))
r, calls, _ = account(["--add", "claude-aa11bb", "Team token"], "sk-ant-oat-good",
                      have={"claude-aa11bb": {"label": "Old", "logged_in": True}})
check(r.returncode == 0 and calls == ["account.list", "account.rename", "account.login", "account.list"],
      "--add again finds the account and only renames it", r.stderr + str(calls))
r, calls, _ = account(["--add", "claude-aa11bb", "Team token"], "sk-ant-oat-bad\n")
check(r.returncode != 0 and "NOT signed in" in r.stderr, "a token the person's daemon will not take fails the command", r.stderr)
r, calls, got = account(["--remove", "claude-aa11bb"], have={"claude-aa11bb": {"label": "Team token", "logged_in": True}})
check(r.returncode == 0 and calls == ["account.list", "account.delete"] and not got["accounts"],
      "--remove ID deletes that account", r.stderr + str(got))
for label, args in [("this computer's own account", ["--remove", "default-claude"]),
                    ("an id that is a path", ["--remove", "claude-../x"]),
                    ("an id with capitals", ["--add", "claude-AA11BB", "Team"]),
                    ("a label that runs a command", ["--add", "claude-aa11bb", "$(id)"]),
                    ("a label with a line break", ["--add", "claude-aa11bb", "a\nb"]),
                    ("a label that looks like a flag", ["--add", "claude-aa11bb", "-x"]),
                    ("a label of 41 characters", ["--add", "claude-aa11bb", "a" * 41]),
                    ("no label", ["--add", "claude-aa11bb"]),
                    ("a flag it does not know", ["--share", "claude-aa11bb"])]:
    r, calls, _ = account(args, "sk-ant-oat-good\n")
    check(r.returncode != 0 and not calls, f"refused: {label}", r.stdout + r.stderr)

# --- divan-person repos: the company's repos in a person's projects folder ---------------
print("divan-person: repos")
REPOS, HOMEP = TMP / "repos", TMP / "rhome"
(HOMEP / "projects").mkdir(parents=True)
def git(*a, cwd=None):
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *a], cwd=cwd,
                          capture_output=True, text=True, check=True).stdout.strip()
work = TMP / "rwork"
git("init", "-q", "-b", "main", str(work)); (work / "a").write_text("1"); git("add", "a", cwd=work); git("commit", "-qm", "1", cwd=work)
for n in ("app", "web"):
    git("clone", "-q", "--bare", str(work), str(REPOS / f"{n}.git"))
(REPOS / "Bad Name.git").mkdir()
(HOMEP / "projects/web").mkdir()                       # theirs, not a clone of the mirror
def repos():
    return bash(LIB + f'REPOS="{REPOS}"\nis_person() {{ true; }}\n'
                f'as_person() {{ shift; HOME="{HOMEP}" "$@"; }}\ncmd_repos {ME}')
r = repos()
app = HOMEP / "projects/app"
check(r.returncode == 0 and (app / "a").read_text() == "1", "a mirror is cloned into their projects folder", r.stdout + r.stderr)
check(not any((HOMEP / "projects/web").iterdir()) and not (HOMEP / "projects/Bad Name").exists(),
      "a folder of theirs with the same name, and a mirror with a bad name, are left alone", r.stderr)
(work / "a").write_text("2"); git("commit", "-qam", "2", cwd=work); git("push", "-q", str(REPOS / "app.git"), "main", cwd=work)
r = repos()
check((app / "a").read_text() == "2", "a clean clone on its default branch moves forward", r.stdout + r.stderr)
(work / "a").write_text("3"); git("commit", "-qam", "3", cwd=work); git("push", "-q", str(REPOS / "app.git"), "main", cwd=work)
(app / "a").write_text("mine")
r = repos()
check((app / "a").read_text() == "mine" and git("rev-parse", "origin/main", cwd=app) == git("rev-parse", "HEAD", cwd=work),
      "a clone with changes is fetched, never moved", r.stdout + r.stderr)

# --- divan-people install --check / --dry-run before people.group exists --------------------
print("divan-people: check before group exists")
fresh_pack = TMP / "fresh-pack"; fresh_pack.mkdir(mode=0o700)
missing_group = "divan_uncreated_grp"
(fresh_pack / "site.json").write_text(json.dumps({
    "admin": {"user": ME},
    "people": {"group": missing_group},
    "paths": {
        "code": str(TMP / "np/code"),
        "hermes": str(TMP / "np/hermes"),
        "browsers": str(TMP / "np/browsers"),
        "brain": str(TMP / "np/brain"),
        "repos": str(TMP / "np/repos"),
        "requests": str(TMP / "np/spool"),
        "state": str(TMP / "np/state"),
    },
}))
for flag in ("--check", "--dry-run"):
    rc = subprocess.run([sys.executable, str(HERE / "divan-people"), "install", flag, "--site", str(fresh_pack)],
                        capture_output=True, text=True,
                        env={**os.environ, "DIVAN_PEOPLE_AGENTS": str(TMP / "np/agents")})
    check(rc.returncode == 1 and f"would change: group {missing_group}" in rc.stdout and "KeyError" not in rc.stderr,
          f"install {flag} reports changes without crashing when people.group is not created yet",
          rc.stdout + rc.stderr)

# --- disk-limits.sh: failed clean-ask retries, and warning band resets higher thresholds ----
print("disk-limits.sh")
dl_dir = TMP / "disk-limits"
(dl_dir / "checkout/daemon/.venv/bin").mkdir(parents=True)
(dl_dir / "site").mkdir(parents=True)
(dl_dir / "state").mkdir(parents=True)
(dl_dir / "admin/.divan").mkdir(parents=True)
pushes_file = dl_dir / "pushes.log"
asks_file = dl_dir / "asks.log"
gb_file = dl_dir / "mira.gb"
ask_fail = dl_dir / "ask.fail"
(dl_dir / "site/limits.conf").write_text("mira 50\n")
(dl_dir / "site.conf").write_text(
    f"SITE_DIR='{dl_dir / 'site'}'\nSTATE='{dl_dir / 'state'}'\n"
    f"ADMIN_HOME='{dl_dir / 'admin'}'\nCHECKOUT='{dl_dir / 'checkout'}'\n"
    "DISK_FLOOR_GB='20'\nDISK_WARN_PCT='80'\nDISK_STOP_PCT='120'\n"
)
fake_py = dl_dir / "checkout/daemon/.venv/bin/python"
fake_py.write_text(f"#!/bin/sh\nshift; shift; shift\necho \"$*\" >> '{pushes_file}'\necho pushed\n")
fake_py.chmod(0o755)

def run_disk_limits(gb: int, fail_ask: bool = False) -> tuple[list[str], int]:
    gb_file.write_text(str(gb * 1048576))
    if fail_ask:
        ask_fail.write_text("1")
    else:
        ask_fail.unlink(missing_ok=True)
    pushes_before = len(pushes_file.read_text().splitlines()) if pushes_file.exists() else 0
    asks_before = len(asks_file.read_text().splitlines()) if asks_file.exists() else 0
    script = f"""
df() {{ printf 'Filesystem 1G-blocks Used Avail\\n/dev/disk1 900 100 500\\n'; }}
sudo() {{
  shift; shift
  case "$1" in
    usage) printf 'mira %s\\n' "$(cat '{gb_file}')" ;;
    clean|stop) return 0 ;;
    clean-ask)
      echo "$*" >> '{asks_file}'
      [ -f '{ask_fail}' ] && return 1
      return 0
      ;;
  esac
}}
source '{HERE / "disk-limits.sh"}'
"""
    res = bash(script, env={"DIVAN_PEOPLE_CONF": str(dl_dir / "site.conf"),
                            "DIVAN_SITE_DIR": str(dl_dir / "site"),
                            "DIVAN_PEOPLE_STATE": str(dl_dir / "state")})
    assert res.returncode == 0, res.stdout + res.stderr
    pushes_now = pushes_file.read_text().splitlines()[pushes_before:] if pushes_file.exists() else []
    asks_now = (len(asks_file.read_text().splitlines()) if asks_file.exists() else 0) - asks_before
    return [ln.split()[0] for ln in pushes_now if ln.strip()], asks_now

p1, a1 = run_disk_limits(52, fail_ask=True)
check(a1 == 1 and p1 == [], "a clean-ask that fails does not mark the clean-up as running", (p1, a1))
p2, a2 = run_disk_limits(52, fail_ask=False)
check(a2 == 1 and p2 == ["over"], "the next pass retries clean-ask and reports the overrun once it opens", (p2, a2))
p3, a3 = run_disk_limits(52, fail_ask=False)
check(a3 == 0 and p3 == [], "while still over the limit, clean-ask is not repeated every hour", (p3, a3))
p4, _ = run_disk_limits(60)
check(p4 == ["stop"], "reaching the stop threshold reports the stop", p4)
p5, _ = run_disk_limits(45)
check(p5 == ["warn"], "dropping only into the warning band reports warn and clears higher markers", p5)
p6, a6 = run_disk_limits(52)
check(a6 == 1 and p6 == ["over"], "returning over the limit from the warning band asks and reports again", (p6, a6))
p7, _ = run_disk_limits(60)
check(p7 == ["stop"], "returning to the stop threshold after the warning band reports stop again", p7)

# --- divan-person as_person: detached session, no terminal, system PATH, process-group timeout ---
print("divan-person: as_person isolation and timeout")
import pty, signal, sqlite3, time
as_bin = TMP / "asbin"; as_bin.mkdir()
sudo_meta = TMP / "sudo.meta"
# A stand-in sudo on PATH: records that setsid() already ran before sudo was
# entered and that its parent is the Perl supervisor outside sudo; when
# FAKE_SUDO_PTY=1, starts a second session of its own like sudo use_pty.
(as_bin / "sudo").write_text(f"""#!/usr/bin/python3 -I
import os, sys
with open({str(sudo_meta)!r}, "w") as f:
    f.write(f"pid={{os.getpid()}} ppid={{os.getppid()}} sid={{os.getsid(0)}} pgid={{os.getpgrp()}}\\n")
args = sys.argv[4:]  # drop -u NAME -H
if os.environ.get("FAKE_SUDO_SETSID") == "1":
    p = os.fork()
    if p == 0:
        os.setsid()
        os.execvp(args[0], args)
    _, st = os.waitpid(p, 0)
    sys.exit(os.waitstatus_to_exitcode(st))
os.execvp(args[0], args)
""")
(as_bin / "sudo").chmod(0o755)
master_fd, slave_fd = pty.openpty()
pty_script = (
    LIB + "set -euo pipefail\n"
    f'export PATH="{as_bin}:$PATH"\n'
    f'as_person {ME} /bin/sh -c \''
    'echo "as_path=$PATH"; '
    'echo "which_id=$(command -v id)"; '
    '/usr/bin/python3 -c "'
    'import fcntl, os, termios; '
    'print(\\"tty=\\" + str((os.isatty(0), os.isatty(1), os.isatty(2)))); '
    't = \\"closed\\"\n'
    'try:\n open(\\"/dev/tty\\", \\"r+\\"); t = \\"open\\"\n'
    'except OSError:\n pass\n'
    's = \\"refused\\"\n'
    'try:\n fcntl.ioctl(1, termios.TIOCSTI, b\\"x\\"); s = \\"accepted\\"\n'
    'except OSError:\n pass\n'
    'print(\\"dev_tty=\\" + t + \\" tiocsti=\\" + s)'
    '"\''
)
proc = subprocess.Popen(["/bin/bash", "-c", pty_script], stdin=slave_fd, stdout=slave_fd, stderr=slave_fd,
                        start_new_session=True)
os.close(slave_fd)
pty_chunks = []
while True:
    try:
        chunk = os.read(master_fd, 4096)
        if not chunk:
            break
        pty_chunks.append(chunk)
    except OSError:
        break
os.close(master_fd)
proc.wait(timeout=10)
pty_out = b"".join(pty_chunks).decode("utf-8", "replace")
meta_vals = dict(kv.split("=") for kv in sudo_meta.read_text().strip().split()) if sudo_meta.exists() else {}
as_path = next((ln.split("=", 1)[1].strip() for ln in pty_out.splitlines() if ln.startswith("as_path=")), "")
check(proc.returncode == 0 and "which_id=/usr/bin/id" in pty_out
      and "/usr/bin:" in as_path and f"/Users/{ME}/.local/bin" in as_path
      and as_path.index("/usr/bin") < as_path.index(f"/Users/{ME}/.local/bin")
      and meta_vals.get("pid") == meta_vals.get("sid") == meta_vals.get("pgid")
      and "tty=(False, False, False)" in pty_out and "dev_tty=closed tiocsti=refused" in pty_out,
      "as_person runs setsid() before sudo, hides tty descriptors, and puts /usr/bin before ~/.local/bin in PATH",
      pty_out + " meta=" + str(meta_vals))

pid_file = TMP / "child.pid"
t0 = time.monotonic()
r = bash(LIB + f'export PATH="{as_bin}:$PATH"; export FAKE_SUDO_SETSID=1\n'
         f'AS_PERSON_TIMEOUT=1 as_person {ME} /bin/sh -c '
         f'\'sleep 30 & echo $! > "{pid_file}"; wait\'')
dt = time.monotonic() - t0
bg_pid = int(pid_file.read_text().strip()) if pid_file.exists() else -1
try:
    os.kill(bg_pid, 0); alive = True
except OSError:
    alive = False
check(r.returncode == 124 and dt < 5 and bg_pid > 0 and not alive,
      "the outer supervisor times out and ends every descendant process group, including across a nested sudo session",
      f"rc={r.returncode} dt={dt:.2f} alive={alive}")

# Also verify update-people.sh's run_timed does not hang in waitpid or pipe EOF when kill returns EPERM (setuid sudo).
eperm_dir = TMP / "perl_eperm"; eperm_dir.mkdir()
(eperm_dir / "NoKill.pm").write_text("package NoKill;\nuse POSIX ();\nBEGIN { *CORE::GLOBAL::kill = sub { $! = POSIX::EPERM; return 0 }; }\n1;\n")
eperm_pid = TMP / "eperm.pid"
up_timed_src = (HERE / "update-people.sh").read_text().split("# The root helpers and site.conf", 1)[0].split("HELPER_TIMEOUT=", 1)[1]
t0 = time.monotonic()
r_ep = bash(
    "HELPER_TIMEOUT=" + up_timed_src + "\n"
    f'out=$(PERL5OPT="-I{eperm_dir} -MNoKill" run_timed 1 /bin/sh -c \'echo partial-line; echo $$ > "{eperm_pid}"; exec sleep 30\')\n'
    'rc=$?\n'
    'printf "rc=%s out=%s\\n" "$rc" "$out"\n'
)
dt_ep = time.monotonic() - t0
ep_pid = int(eperm_pid.read_text().strip()) if eperm_pid.exists() else -1
if ep_pid > 0:
    try:
        os.kill(ep_pid, signal.SIGKILL)
    except OSError:
        pass
check("rc=124 out=partial-line" in r_ep.stdout and dt_ep < 5,
      "run_timed returns 124 promptly via WNOHANG without hanging on waitpid or stdout pipes when kill gets EPERM",
      f"dt={dt_ep:.2f} stdout={r_ep.stdout!r} stderr={r_ep.stderr!r}")

# --- divan-person: FIFOs in a person's home never block setup ----------------------------
print("divan-person: non-regular files in home")
kc_home = TMP / "kchome"
(kc_home / ".divan").mkdir(parents=True)
os.mkfifo(kc_home / ".divan/keychain.key")
t0 = time.monotonic()
r = bash(LIB + f'as_person() {{ shift; HOME="{kc_home}" "$@"; }}\nkeychain_setup {ME}')
check(r.returncode != 0 and time.monotonic() - t0 < 3,
      "a FIFO at keychain.key is refused at once without blocking", f"rc={r.returncode}")

hh = TMP / "hhome/.hermes"; hh.mkdir(parents=True)
os.mkfifo(hh / ".divan-person-ready")
hinst = TMP / "hermes-inst"
(hinst / "hermes-agent/.hermes/bin").mkdir(parents=True)
(hinst / "hermes-agent/.hermes/bin/hermes").write_text("#!/bin/sh\nexit 0\n")
(hinst / "hermes-agent/.hermes/bin/hermes").chmod(0o755)
hmod = TMP / "hmod/hermes_cli"; hmod.mkdir(parents=True)
(hmod / "__init__.py").write_text("")
(hmod / "config.py").write_text('DEFAULT_CONFIG = {"_config_version": 3}\ndef set_config_value(k, v, force=False): pass\n')
(hmod / "post_update.py").write_text("if __name__ == '__main__':\n    pass\n")
hpy = TMP / "hpy"
hpy.write_text(f"#!/bin/sh\n[ \"$1\" = -I ] && shift\nPYTHONPATH='{TMP / 'hmod'}' exec '{sys.executable}' \"$@\"\n")
hpy.chmod(0o755)
t0 = time.monotonic()
r = bash(LIB + f'HERMES="{hinst}"\nhermes_python() {{ echo "{hpy}"; }}\n'
         f'as_person() {{ shift; HERMES_HOME="{hh}" "$@"; }}\nhermes_home_setup {ME}')
check(r.returncode == 0 and time.monotonic() - t0 < 5 and (hh / ".divan-person-ready").is_file()
      and not stat.S_ISFIFO((hh / ".divan-person-ready").lstat().st_mode),
      "a FIFO at .divan-person-ready is replaced cleanly without blocking", r.stderr)

# --- divan-person requests_spool: descriptor-bound, never follows symlinks ----------------
print("divan-person: requests_spool")
spool_dir = TMP / "req-spool"; spool_dir.mkdir(mode=0o710)
r = bash(LIB + f'SPOOL="{spool_dir}"; ADMIN="{ME}"\nis_person() {{ return 1; }}\nrequests_spool {ME}')
led = subprocess.run(["/bin/ls", "-led", str(spool_dir / ME)], capture_output=True, text=True).stdout
check(r.returncode == 0 and stat.S_IMODE((spool_dir / ME).lstat().st_mode) == 0o700 and f"user:{ME} allow" in led,
      "requests_spool creates the person's 0700 folder with the admin's ACL", r.stderr + led)
outside = TMP / "outside-target"; outside.mkdir(mode=0o755)
shutil.rmtree(spool_dir / ME)
(spool_dir / ME).symlink_to(outside)
r = bash(LIB + f'SPOOL="{spool_dir}"; ADMIN="{ME}"\nis_person() {{ return 1; }}\nrequests_spool {ME}')
outside_led = subprocess.run(["/bin/ls", "-led", str(outside)], capture_output=True, text=True).stdout
check(r.returncode != 0 and stat.S_IMODE(outside.lstat().st_mode) == 0o755 and f"user:{ME} allow" not in outside_led,
      "requests_spool refuses a symlink in the spool without touching its target", r.stderr + outside_led)

# --- divan-person add: no password in argv and password authentication disabled ----------
print("divan-person: add user password policy")
add_bin = TMP / "add-bin"; add_bin.mkdir()
for n in ("divan", "divan-serve", "divan-firewall"):
    (add_bin / n).write_text("#!/bin/sh\nexit 0\n"); (add_bin / n).chmod(0o755)
add_calls = TMP / "add2.log"
r = bash(
    LIB + f"""
BIN="{add_bin}/divan"; SERVE="{add_bin}/divan-serve"
id() {{ return 1; }}
sysadminctl() {{ echo "sysadminctl:$*" >> "{add_calls}"; }}
dscl() {{ echo "dscl:$*" >> "{add_calls}"; }}
dseditgroup() {{ echo "dseditgroup:$*" >> "{add_calls}"; }}
createhomedir() {{ return 1; }}
cmd_add test 8811
"""
)
recorded = add_calls.read_text() if add_calls.exists() else ""
check("sysadminctl:-addUser test -fullName Divan test -shell /bin/zsh -home /Users/test" in recorded
      and "-password" not in recorded
      and "dscl:. -create /Users/test Password *" in recorded
      and "dscl:. -delete /Users/test AuthenticationAuthority" in recorded
      and "dscl:. -delete /Users/test dsAttrTypeNative:ShadowHashData" in recorded,
      "cmd_add passes no password on sysadminctl's command line and locks password login", recorded)

# --- divan-clean-chat.py: long turns, timeout fallback, and --detach ---------------------
print("divan-clean-chat.py")
cc_pkg = TMP / "ccpkg/divan"; cc_pkg.mkdir(parents=True)
(cc_pkg / "__init__.py").write_text("")
(cc_pkg / "config.py").write_text("""import os
from pathlib import Path
CONFIG_DIR = Path(os.environ["FAKE_CC_HOME"])
class _Dev:
    def __init__(self, i, t): self.id, self.push_token = i, t
class Config:
    def __init__(self):
        self.allowed_roots = [str(CONFIG_DIR)]
        self.host_name = "mac"
        self.devices = {"d1": _Dev("d1", "tok-1")}
    @staticmethod
    def load():
        return Config()
""")
(cc_pkg / "__main__.py").write_text("""import json, os
async def _protocol(cfg, typ, data):
    with open(os.environ["FAKE_CC_LOG"], "a") as f:
        f.write(json.dumps(["rpc", typ, data]) + "\\n")
    return {"id": "c1"} if typ == "chat.create" else {}
""")
(cc_pkg / "push.py").write_text("""import json, os
async def send_push(tokens, title, body, payload):
    with open(os.environ["FAKE_CC_LOG"], "a") as f:
        f.write(json.dumps(["push", tokens, title, payload]) + "\\n")
""")

def make_cc_db(home_dir, status="running", text="", done=0):
    home_dir.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(home_dir / "db.sqlite"))
    conn.execute("create table if not exists chats (id text primary key, status text)")
    conn.execute("create table if not exists events (seq integer primary key, chat_id text, type text, payload text)")
    conn.execute("delete from chats"); conn.execute("delete from events")
    conn.execute("insert into chats values ('c1', ?)", (status,))
    if text:
        conn.execute("insert into events values (1, 'c1', 'message.assistant', ?)", (json.dumps({"text": text}),))
    if done:
        conn.execute("insert into events values (2, 'c1', 'turn.done', '{}')")
    conn.commit(); conn.close()

def run_cc(case_code, home_dir, log_file, stdin_data="{}"):
    env = {**os.environ, "PYTHONPATH": str(cc_pkg.parent), "FAKE_CC_HOME": str(home_dir), "FAKE_CC_LOG": str(log_file)}
    return subprocess.run([sys.executable, "-c", case_code], input=stdin_data, capture_output=True, text=True, env=env, timeout=15)

cc_src = str(ROOT_HELPERS / "divan-clean-chat.py")
# Case 1: turn still running when watch limit expires -> unarchived and pushed (never hidden)
h1, l1 = TMP / "cch1", TMP / "ccl1.jsonl"
make_cc_db(h1, status="running", text="", done=0)
r = run_cc(f"""import asyncio, importlib.util
spec = importlib.util.spec_from_file_location("cc", {cc_src!r})
cc = importlib.util.module_from_spec(spec); spec.loader.exec_module(cc)
assert cc.WAIT_S >= 3600
cc.WAIT_S = 0.05; cc.POLL_S = 0.02
asyncio.run(cc.main(["55", "50"]))
""", h1, l1)
ev1 = [json.loads(x) for x in l1.read_text().splitlines()]
check(r.returncode == 0 and ["rpc", "chat.update", {"chat_id": "c1", "archived": 0}] in ev1
      and any(e[0] == "push" for e in ev1) and "shown to the person" in r.stdout,
      "when the multi-hour watch limit expires on a still-running turn, the chat is unarchived and notified",
      r.stdout + r.stderr + str(ev1))

# Case 2: turn finishes without asking anything -> stays archived, no push
h2, l2 = TMP / "cch2", TMP / "ccl2.jsonl"
make_cc_db(h2, status="idle", text="Freed 8 GB of caches.", done=1)
r = run_cc(f"""import asyncio, importlib.util
spec = importlib.util.spec_from_file_location("cc", {cc_src!r})
cc = importlib.util.module_from_spec(spec); spec.loader.exec_module(cc)
cc.WAIT_S = 1.0; cc.POLL_S = 0.02
asyncio.run(cc.main(["55", "50"]))
""", h2, l2)
ev2 = [json.loads(x) for x in l2.read_text().splitlines()]
check(r.returncode == 0 and ["rpc", "chat.update", {"chat_id": "c1", "archived": 0}] not in ev2
      and not any(e[0] == "push" for e in ev2) and "ended, nothing to ask" in r.stdout,
      "when the turn ends with no question, the chat stays archived and quiet", r.stdout + str(ev2))

# Case 3: --detach survives the caller's process group ending and notifies when the late question arrives
h3, l3 = TMP / "cch3", TMP / "ccl3.jsonl"; cc_out = TMP / "cc3.out"
make_cc_db(h3, status="running", text="", done=0)
env3 = {**os.environ, "PYTHONPATH": str(cc_pkg.parent), "FAKE_CC_HOME": str(h3), "FAKE_CC_LOG": str(l3)}
with open(cc_out, "w") as outf:
    p3 = subprocess.Popen(
        [sys.executable, "-c", f"""import importlib.util
spec = importlib.util.spec_from_file_location("cc", {cc_src!r})
cc = importlib.util.module_from_spec(spec); spec.loader.exec_module(cc)
cc.WAIT_S = 5.0; cc.POLL_S = 0.05
cc.cli(["--detach", "55", "50"])
"""],
        stdin=subprocess.PIPE, stdout=outf, stderr=outf, env=env3, start_new_session=True)
    p3.stdin.write(b"{}"); p3.stdin.close()
    p3.wait(timeout=5)
try:
    os.killpg(p3.pid, signal.SIGTERM)
except ProcessLookupError:
    pass
time.sleep(0.15)
make_cc_db(h3, status="idle", text="Disk clean-up is needed; may I delete these files?\n~/old.iso 12 GB", done=1)
deadline = time.monotonic() + 4
while time.monotonic() < deadline:
    ev3 = [json.loads(x) for x in l3.read_text().splitlines()] if l3.exists() else []
    if any(e[0] == "push" for e in ev3):
        break
    time.sleep(0.05)
check(p3.returncode == 0 and ["rpc", "chat.update", {"chat_id": "c1", "archived": 0}] in ev3
      and any(e[0] == "push" for e in ev3) and "asked the person" in cc_out.read_text(),
      "--detach watches in its own session past the caller's group exit and surfaces a late question",
      cc_out.read_text() + str(ev3))

# --- divan-person stop/start/restart + disk-limits.sh & update-people.sh -----------------
print("divan-person & update-people.sh: persistent stop, ancestor checkout, deps retry, owed retries")
up_root = TMP / "up"; up_root.mkdir()
up_plists = up_root / "plists"; up_plists.mkdir()
up_logs = up_root / "launchd-logs"; up_stopped = up_root / "stopped"
up_state = up_root / "state"; up_state.mkdir()
up_site = up_root / "site"; up_site.mkdir(mode=0o700)
lctl_log = up_root / "launchctl.log"
helper_events = up_root / "helper-events.log"
usage_file = up_root / "usage.txt"

src_repo = up_root / "src"; dst_repo = up_root / "dst"
git("init", "-q", "-b", "main", str(src_repo))
(src_repo / ".gitignore").write_text("daemon/.venv/\ndaemon/divan/webui/\n")
(src_repo / "daemon").mkdir()
(src_repo / "daemon/pyproject.toml").write_text('[project]\nname = "divan"\nversion = "0.1.0"\n')
(src_repo / "app.txt").write_text("v1\n")
git("add", "-A", cwd=src_repo); git("commit", "-qm", "v1", cwd=src_repo)
sha_a = git("rev-parse", "HEAD", cwd=src_repo)
git("clone", "-q", "-b", "main", str(src_repo), str(dst_repo))

fake_venv = dst_repo / "daemon/.venv/bin"; fake_venv.mkdir(parents=True)
pip_fail = up_root / "pip-fail"
pip_calls = up_root / "pip.calls"
(fake_venv / "pip").write_text(f"""#!/bin/sh
echo "$*" >> "{pip_calls}"
[ -f "{pip_fail}" ] && exit 1
exit 0
"""); (fake_venv / "pip").chmod(0o755)
(fake_venv / "python").write_text(f"#!/bin/sh\nexec '{sys.executable}' \"$@\"\n"); (fake_venv / "python").chmod(0o755)

src_venv = src_repo / "daemon/.venv/bin"; src_venv.mkdir(parents=True)
(src_venv / "python").write_text(
    "#!/bin/sh\nif [ \"$1\" = \"-c\" ]; then exit 0; fi\nexit 0\n"
); (src_venv / "python").chmod(0o755)

# Seed plists for two people (mira and theo) through real divan-person write_plist.
seed = bash(
    LIB + f"""
PLISTS="{up_plists}"; LAUNCHD_LOGS="{up_logs}"; STOPPED_DIR="{up_stopped}"; LINK_PORTS=; LINK_DOMAIN=
hermes_ready() {{ return 0; }}
chown() {{ :; }}
write_plist mira 8801
write_plist theo 8803
"""
)
check(seed.returncode == 0, "seeded mira and theo plists", seed.stderr)

# Stand-in helper sourcing real divan-person functions, plus a sudo shim without root.
up_bin = up_root / "bin"; up_bin.mkdir()
(up_bin / "sudo").write_text('#!/bin/sh\n[ "$1" = "-n" ] && shift\nexec "$@"\n'); (up_bin / "sudo").chmod(0o755)
fail_once = up_root / "fail-theo-restart"
fail_hermes = up_root / "fail-theo-hermes"
hang_mira = up_root / "hang-mira-restart"
hang_kid = up_root / "hang-mira.pid"
helper_script = up_root / "divan-person-sim"
helper_script.write_text(f"""#!/bin/bash
set -euo pipefail
source "{ROOT_HELPERS / 'divan-person'}"
PLISTS="{up_plists}"
LAUNCHD_LOGS="{up_logs}"
STOPPED_DIR="{up_stopped}"
FIREWALL=/usr/bin/true
LINK_PORTS=
LINK_DOMAIN=
id() {{ return 0; }}
is_person() {{ case "$1" in mira|theo) return 0 ;; *) return 1 ;; esac; }}
chown() {{ :; }}
hermes_ready() {{ return 0; }}
hermes_home_setup() {{
  echo "hermes:$1" >> "{helper_events}"
  if [ "$1" = theo ] && [ -f "{fail_hermes}" ]; then return 1; fi
  return 0
}}
launchctl() {{
  echo "$*" >> "{lctl_log}"
  case "$*" in
    "print-disabled system")
      for f in "$STOPPED_DIR"/*; do
        [ -e "$f" ] && printf '\\t\\t"%s.%s" => disabled\\n' "$LABEL_PREFIX" "$(basename "$f")"
      done
      return 0 ;;
    "print system/"*)
      n=${{2#system/$LABEL_PREFIX.}}
      [ ! -e "$STOPPED_DIR/$n" ] && echo "state = running"
      return 0 ;;
    "bootstrap system "*)
      case "$3" in *theo*) [ -f "{fail_once}" ] && return 1 ;; esac
      case "$3" in *mira*)
        if [ -f "{hang_mira}" ]; then
          sleep 30 &
          echo $! > "{hang_kid}"
          wait
        fi ;;
      esac
      echo "bootstrap:$(basename "$3" .plist)" >> "{helper_events}"
      return 0 ;;
  esac
  return 0
}}
cmd_usage() {{ cat "{usage_file}"; }}
cmd_clean() {{ echo "clean:$1" >> "{helper_events}"; }}
cmd_repos() {{ echo "repos:$1" >> "{helper_events}"; }}
case "${{1:-}}" in
  restart) shift; echo "call:restart:$1" >> "{helper_events}"; cmd_restart "$@" ;;
  start)   shift; echo "call:start:$1" >> "{helper_events}"; cmd_start "$@" ;;
  stop)    shift; echo "call:stop:$1" >> "{helper_events}"; cmd_stop "$@" ;;
  hermes)  shift; cmd_hermes "$@" ;;
  list)    cmd_list ;;
  usage)   cmd_usage ;;
  clean)   shift; cmd_clean "$@" ;;
  repos)   shift; cmd_repos "$@" ;;
  *) echo "usage: divan-person ..."; exit 1 ;;
esac
""")
helper_script.chmod(0o755)

(up_site / "limits.conf").write_text("default 50\n")
(up_site / "repos.conf").write_text("")
up_conf = up_root / "site.conf"
up_conf.write_text("\n".join([
    f"ADMIN='{ME}'", f"ADMIN_HOME='{up_root / 'admin-home'}'", f"CHECKOUT='{src_repo}'",
    f"CODE='{dst_repo}'", f"HERMES='{up_root / 'hermes'}'", f"HERMES_SOURCE='{up_root / 'no-hsrc'}'",
    f"REPOS='{up_root / 'repos'}'", f"SITE_DIR='{up_site}'", f"STATE='{up_state}'",
    "DISK_FLOOR_GB='1'", "DISK_WARN_PCT='80'", "DISK_STOP_PCT='120'",
]) + "\n")
(up_root / "admin-home/.divan").mkdir(parents=True)

up_env = {
    **os.environ,
    "DIVAN_PEOPLE_CONF": str(up_conf),
    "DIVAN_SITE_DIR": str(up_site),
    "DIVAN_PEOPLE_STATE": str(up_state),
    "DIVAN_PEOPLE_HELPER": str(helper_script),
    "DIVAN_PEOPLE_PATH": str(up_bin),
    "UPDATE_PEOPLE_TIMEOUT": "1",
}

def run_update():
    return subprocess.run(["/bin/bash", str(HERE / "update-people.sh")], capture_output=True, text=True, env=up_env, timeout=20)

# 1. mira exceeds 120% disk limit -> disk-limits.sh stops mira ->
#    an update lands -> theo restarts on the new commit while mira stays stopped; explicit start brings mira back.
usage_file.write_text(f"mira {65 * 1048576}\ntheo {10 * 1048576}\n")
disk_run = subprocess.run(
    ["/bin/bash", "-c", f'export PATH="{up_bin}:$PATH"; source "{HERE / "lib.sh"}"; '
                        f'sed "s|^export PATH=.*|export PATH={up_bin}:/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin|; '
                        f's|HELPER=/usr/local/sbin/divan-person|HELPER={helper_script}|" "{HERE / "disk-limits.sh"}" > "{up_root}/disk-run.sh"; '
                        f'sed "s|HELPER=/usr/local/sbin/divan-person|HELPER={helper_script}|" "{HERE / "lib.sh"}" > "{up_root}/lib.sh"; '
                        f'cp "{HERE / "push_admin.py"}" "{up_root}/push_admin.py" 2>/dev/null || true; '
                        f'/bin/bash "{up_root}/disk-run.sh"'],
    capture_output=True, text=True, env=up_env, timeout=15)
check((up_stopped / "mira").exists() and not (up_stopped / "theo").exists()
      and f"disable system/com.divan.person.mira" in lctl_log.read_text()
      and pb("Disabled", up_plists / "com.divan.person.mira.plist") == "true",
      "disk-limits stops mira persistently (disabled in launchd and marked Disabled in the plist)",
      disk_run.stderr + lctl_log.read_text())

helper_events.write_text("")
(src_repo / "app.txt").write_text("v2\n")
git("commit", "-qam", "v2", cwd=src_repo)
sha_b = git("rev-parse", "HEAD", cwd=src_repo)
r = run_update()
ev = helper_events.read_text()
check(r.returncode == 0 and git("rev-parse", "HEAD", cwd=dst_repo) == sha_b
      and "bootstrap:com.divan.person.theo" in ev and "bootstrap:com.divan.person.mira" not in ev
      and (up_stopped / "mira").exists() and pb("Disabled", up_plists / "com.divan.person.mira.plist") == "true",
      "a person stopped for a full disk stays stopped through an update while active people restart",
      r.stderr + ev)

helper_events.write_text("")
r_start = subprocess.run([str(helper_script), "start", "mira"], capture_output=True, text=True)
check(r_start.returncode == 0 and not (up_stopped / "mira").exists()
      and "bootstrap:com.divan.person.mira" in helper_events.read_text()
      and pb("Disabled", up_plists / "com.divan.person.mira.plist") == "",
      "an explicit divan-person start enables and starts the stopped person again",
      r_start.stdout + r_start.stderr + helper_events.read_text())

# 2. admin checkout resets back to an older commit (sha_a) while dst is on sha_b -> no restarts, logged once.
helper_events.write_text("")
up_log = up_state / "update-people.log"; up_log.unlink(missing_ok=True)
git("reset", "--hard", "-q", sha_a, cwd=src_repo)
r1 = run_update()
r2 = run_update()
log_txt = up_log.read_text() if up_log.exists() else ""
check(r1.returncode == 0 and r2.returncode == 0 and git("rev-parse", "HEAD", cwd=dst_repo) == sha_b
      and "bootstrap:" not in helper_events.read_text()
      and log_txt.count("is ahead of checkout") == 1,
      "when the admin checkout goes back to an older commit, nobody is restarted and it is logged once",
      log_txt + helper_events.read_text())
git("reset", "--hard", "-q", sha_b, cwd=src_repo)

# 3. pyproject.toml changes and pip fails on pass 1 -> no restarts until pip succeeds on pass 2.
helper_events.write_text(""); pip_calls.unlink(missing_ok=True)
pip_fail.touch()
(src_repo / "daemon/pyproject.toml").write_text('[project]\nname = "divan"\nversion = "0.2.0"\n')
git("commit", "-qam", "deps", cwd=src_repo)
sha_c = git("rev-parse", "HEAD", cwd=src_repo)
r1 = run_update()
ev_after_fail = helper_events.read_text()
check(r1.returncode == 0 and git("rev-parse", "HEAD", cwd=dst_repo) == sha_c
      and "bootstrap:" not in ev_after_fail and (up_state / "update-people.deps-owed").exists(),
      "when pip install fails after a pyproject.toml change, daemons are not restarted on missing dependencies",
      ev_after_fail)
pip_fail.unlink()
r2 = run_update()
ev_after_fix = helper_events.read_text()
check(r2.returncode == 0 and not (up_state / "update-people.deps-owed").exists()
      and len(pip_calls.read_text().splitlines()) == 2
      and "bootstrap:com.divan.person.mira" in ev_after_fix and "bootstrap:com.divan.person.theo" in ev_after_fix,
      "the next pass retries pip install and restarts everyone once dependencies succeed",
      ev_after_fix + pip_calls.read_text())

# 4. a hung person (mira) and a failed restart (theo) do not block others and are retried on the next pass.
helper_events.write_text("")
hang_mira.touch(); fail_once.touch()
(src_repo / "app.txt").write_text("v4\n")
git("commit", "-qam", "v4", cwd=src_repo)
t0 = time.monotonic()
r1 = run_update()
dt = time.monotonic() - t0
kid_pid = int(hang_kid.read_text().strip()) if hang_kid.exists() else -1
try:
    os.kill(kid_pid, 0); kid_alive = True
except OSError:
    kid_alive = False
check(r1.returncode == 0 and dt < 8 and kid_pid > 0 and not kid_alive
      and "call:restart:theo" in helper_events.read_text()
      and (up_state / "owed-restart/mira").exists() and (up_state / "owed-restart/theo").exists(),
      "a hung helper call is killed with its group so the loop reaches theo, and both failed restarts remain owed",
      f"dt={dt:.2f} kid_alive={kid_alive} ev={helper_events.read_text()}")
hang_mira.unlink()
helper_events.write_text("")
r2 = run_update()
check(r2.returncode == 0 and "bootstrap:com.divan.person.mira" in helper_events.read_text()
      and not (up_state / "owed-restart/mira").exists() and (up_state / "owed-restart/theo").exists(),
      "pass 2 finishes mira and keeps theo owed while theo still fails",
      helper_events.read_text())
fail_once.unlink()
helper_events.write_text("")
r3 = run_update()
check(r3.returncode == 0 and "bootstrap:com.divan.person.theo" in helper_events.read_text()
      and "call:restart:mira" not in helper_events.read_text()
      and not (up_state / "owed-restart/theo").exists(),
      "pass 3 retries only theo and clears the owed restart on success",
      helper_events.read_text())

# 5. a failed Hermes home refresh stays owed for that person and clears on the next pass.
(up_root / "hermes/hermes-agent").mkdir(parents=True, exist_ok=True)
hsrc_repo = up_root / "hsrc"; git("init", "-q", "-b", "main", str(hsrc_repo))
(hsrc_repo / "scripts").mkdir()
(hsrc_repo / "scripts/install.sh").write_text(
    '#!/bin/sh\nmkdir -p "$2"\n'
    'printf \'{"pinnedCommit": "%s"}\\n\' "$8" > "$2/.hermes-bootstrap-complete"\n'
)
(hsrc_repo / "scripts/install.sh").chmod(0o755)
git("add", "-A", cwd=hsrc_repo); git("commit", "-qm", "h1", cwd=hsrc_repo)
up_conf.write_text(up_conf.read_text().replace(f"HERMES_SOURCE='{up_root / 'no-hsrc'}'", f"HERMES_SOURCE='{hsrc_repo}'"))
fail_hermes.touch()
helper_events.write_text("")
r_h1 = run_update()
check(r_h1.returncode == 0 and "hermes:mira" in helper_events.read_text()
      and not (up_state / "owed-hermes/mira").exists() and (up_state / "owed-hermes/theo").exists(),
      "a failed Hermes home refresh stays owed for that person", helper_events.read_text())
fail_hermes.unlink()
helper_events.write_text("")
r_h2 = run_update()
check(r_h2.returncode == 0 and "hermes:theo" in helper_events.read_text()
      and "hermes:mira" not in helper_events.read_text() and not (up_state / "owed-hermes/theo").exists(),
      "the next pass retries and clears the owed Hermes refresh without repeating completed people",
      helper_events.read_text())

print("failed" if bad else "all good"); sys.exit(bool(bad))
