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
      and "pass in quick inet  proto tcp from any to 100.64.0.0/10        port 8790:8899 user 501 flags S/SA no state" in r.stdout
      and "pass in quick inet6 proto tcp from any to fd7a:115c:a1e0::/48  port 8790:8899 user 501 flags S/SA no state" in r.stdout
      and "block return in quick inet  proto tcp from any to 100.64.0.0/10        port 8790:8899 flags S/SA" in r.stdout
      and "block return in quick inet6 proto tcp from any to fd7a:115c:a1e0::/48  port 8790:8899 flags S/SA" in r.stdout
      and "block return out quick inet  proto tcp from any to 100.64.0.0/10        flags S/SA user >= 502" in r.stdout,
      "the admin keeps the rest on loopback and tailnet; people stay out of the tailnet", r.stdout + r.stderr)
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

print("failed" if bad else "all good"); sys.exit(bool(bad))
