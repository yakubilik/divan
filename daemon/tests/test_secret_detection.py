import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from divan import secrets


def test_short_password_said_with_the_word_is_found():
    assert [h.kind for h in secrets.find("password=asd1")] == ["password"]


def test_short_plain_word_after_password_is_not_a_secret():
    assert secrets.find("password: none") == []


def test_pack_word_with_equals_takes_a_value_of_letters_alone(tmp_path):
    pack = tmp_path / "lang" / "tr" / "daemon"
    pack.mkdir(parents=True)
    (pack / "secrets.json").write_text(json.dumps({"password_said": r"codeword(?:\s*[:=]\s*|\s+)"}))
    script = ("from divan import secrets\n"
              "print([h.value for h in secrets.find('codeword=onlyletters')],"
              " secrets.find('codeword onlyletters'), secrets.find('password: onlyletters'))")
    env = {**os.environ, "DIVAN_LANG_DIR": str(tmp_path / "lang"),
           "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
    out = subprocess.run([sys.executable, "-c", script], env=env, capture_output=True, text=True, timeout=30)
    assert out.stdout.strip() == "['onlyletters'] [] []", out.stderr


def test_password_piped_into_sudo_is_found():
    assert [h.value for h in secrets.find("printf '%s\\n' 'asd1' | sudo -S -p '' true")] == ["asd1"]
    assert [h.value for h in secrets.find("echo hunter | sudo -S ls")] == ["hunter"]
    assert secrets.find("echo $PW | sudo -S ls") == []


def test_password_given_to_unlock_keychain_is_found():
    assert [h.value for h in secrets.find("security unlock-keychain -p 'asd1' login.keychain")] == ["asd1"]


class _Keychain:
    def __init__(self):
        self.stored = {}

    def store(self, service, value):
        self.stored[service] = value


def test_scrub_masks_a_sudo_password(tmp_path):
    from divan import scrub
    log = tmp_path / ".claude" / "projects" / "p" / "s.jsonl"
    log.parent.mkdir(parents=True)
    log.write_text('{"text": "echo hunter1 | sudo -S ls"}\n')
    scrub.run(tmp_path, apply=True, keychain=_Keychain(), now=log.stat().st_mtime + 3600)
    assert "hunter1" not in log.read_text()


def test_scrub_rereads_files_marked_clean_by_older_rules(tmp_path):
    from divan import scrub
    log = tmp_path / ".claude" / "projects" / "p" / "s.jsonl"
    log.parent.mkdir(parents=True)
    log.write_text('{"text": "password=asd1"}\n')
    st = log.stat()
    (tmp_path / ".divan").mkdir()
    (tmp_path / ".divan" / scrub.STATE).write_text(json.dumps(
        {"rules": "older", "files": {str(log): [st.st_size, st.st_mtime_ns]}}))
    scrub.run(tmp_path, apply=True, keychain=_Keychain(), now=st.st_mtime + 3600)
    assert "asd1" not in log.read_text()


def test_reading_account_tokens_from_divan_config_is_refused():
    from divan import security
    refused = [
        "cat ~/.divan/config.toml",
        "sed -n 820,880p ~/.divan/config.toml | grep -v token",
        "grep -A6 api_key ~/.divan/config.toml",
        "python3 - <<'EOF'\nimport tomllib,pathlib\nc=tomllib.loads((pathlib.Path.home()/\".divan/config.toml\").read_text())\n"
        "for k,v in c['accounts'].items(): print(k, v)\nEOF",
    ]
    for cmd in refused:
        assert security.prints_secret(cmd) == security.PRINTS_ACCOUNT_TOKENS, cmd
    for cmd in ["grep '^port' ~/.divan/config.toml", "ls ~/.divan/accounts/claude-x ~/.divan/config.toml",
                "cat ~/projects/x/config.toml"]:
        assert security.prints_secret(cmd) is None, cmd


# Values with every kind of sign in them, a long one and letters that are not ASCII
# among them. A value starting like a path, a flag or a variable is not typed as a
# password, and a full stop or comma at the end of a bare value is the sentence's.
PASSWORDS = [
    "Hunter22!",
    "Correct-Horse-9-Battery!With#Many$Signs%2026^And&More*Of(Them)",
    "p@ss:w0rd;x,y.z",
    "a<b>c[1]{2}|3~4^5`6?7+8=9",
    "\u00e9t\u00e9-\u00f8l-\u00df9-\u00f1",
    "back\\slash/and/slash9",
    "Tr0ub4dor'3",
    "Ali'nin-2026!",
    "Tr0ub4dorHorse'3",
    "Pa55(word)",
]
WAYS = [
    ("password: {}", ""), ("the password is {}", " now"), ("DB_PASSWORD={}", ""),
    ('password: "{}"', ""), ('{{"password": "{}", "user": "me"}}', ""), ("pass={}", " ok"),
    ("mysql --db-password={}", " -h db"), ("pwd: {}", ""), ("(password: {}).", ""),
]


@pytest.mark.parametrize("way", WAYS, ids=[w for w, _ in WAYS])
@pytest.mark.parametrize("value", PASSWORDS)
def test_a_password_is_kept_whole_and_the_message_shows_none_of_it(way, value):
    lead, tail = way
    text = lead.format(value) + tail
    kc = _Keychain()
    got = secrets.capture(text, kc)
    service = secrets.service_for("password", value)
    assert kc.stored == {service: value}
    assert got.text == text.replace(value, secrets.placeholder("password", service, value=value))


def test_a_password_after_the_pack_word_is_kept_whole(tmp_path):
    pack = tmp_path / "lang" / "tr" / "daemon"
    pack.mkdir(parents=True)
    (pack / "secrets.json").write_text(json.dumps({"password_said": r"codeword(?:\s*[:=]\s*|\s+)"}))
    script = ("import json, sys\nfrom divan import secrets\n"
              "values = json.loads(sys.stdin.read())\n"
              "print(json.dumps([[(h.value, h.end - h.start) for h in secrets.find(f'codeword: {v} and')]"
              " for v in values]))")
    env = {**os.environ, "DIVAN_LANG_DIR": str(tmp_path / "lang"),
           "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
    out = subprocess.run([sys.executable, "-c", script], env=env, input=json.dumps(PASSWORDS),
                         capture_output=True, text=True, timeout=30)
    assert json.loads(out.stdout) == [[[v, len(v)]] for v in PASSWORDS], out.stderr


def test_a_password_with_half_an_emoji_is_kept():
    value = "Hunter22!\ud83d"
    kc = _Keychain()
    got = secrets.capture(f"password: {value}", kc)
    assert list(kc.stored.values()) == [value] and value not in got.text


# audit: language-data — Turkish sentences saying where a password is kept, a name with its suffix after the word
NAMES_WITH_A_SUFFIX = [
    "şifre Ali'de",
    "Gmail şifrem Chrome'da kayıtlı",
    "mailin şifresi Ayşe'nin defterinde yazıyor",
    "wifi şifresi Ahmet'in telefonunda",
]
# audit: end-language-data


@pytest.mark.skipif(not secrets._TR_SAID_ONLY, reason="no language pack")
@pytest.mark.parametrize("text", NAMES_WITH_A_SUFFIX)
def test_a_name_with_its_suffix_after_the_pack_word_is_not_a_password(text):
    assert secrets.find(text) == []


@pytest.mark.parametrize("text", [
    "password_hash = bcrypt.hashpw(pw, salt)",
    "passwordConfirm: input()",
    "password = get_password(user)",
])
def test_a_line_of_code_after_a_password_name_is_not_a_password(text):
    assert secrets.find(text) == []


@pytest.mark.parametrize("text", [
    "Forgot your password? Just open this page",
    "The password will have been sent",
    "Your Gmail inbox will have been read",
    "password reset: Send Mail Here Now",
])
def test_four_short_words_near_the_word_password_are_not_an_app_password(text):
    assert secrets.find(text) == []


@pytest.mark.parametrize("text", [
    "gmail app password: abcd efgh ijkl mnop",
    "the app password is abcd efgh ijkl mnop",
    "gmail: abcdefghijklmnop",
    "password for gmail = abcd efgh ijkl mnop",
])
def test_an_app_password_with_its_words_is_found(text):
    assert [h.kind for h in secrets.find(text)] == ["apppassword"]


@pytest.mark.parametrize("value, decoded", [
    ("plain-ascii-Value1!", False),
    ("ab\u00f1cd12!", True),
    ("-----BEGIN EC " + "PRIVATE KEY-----\nMHcCAQEE\n-----END EC PRIVATE KEY-----", True),
])
def test_the_read_command_hands_on_the_value_itself(value, decoded):
    """`security -w` prints a value that is not printable ASCII as hex digits: the
    command in the placeholder decodes it, and the guard lets it run into a file or
    a program but not onto the screen."""
    from divan import security
    service = secrets.service_for("pem", value)
    line = secrets.placeholder("pem", service, value=value)
    read = line.split("read with: ", 1)[1].rstrip("]")
    assert read.endswith(" | xxd -r -p") is decoded
    assert security.prints_secret(read) is not None
    assert security.prints_secret(f"{read} > key.pem") is None
    assert security.prints_secret(f"{read} | ssh-add -") is None


# Texts that made a pattern read the rest of the line again from every place in it.
HOSTILE = ["__token", "a_token ", "token:", "api_key-", "sk-ant-", "pass=", "password:", 'password: "a',
           "the password is ", "DB_PASSWORD=", "--password=", "-----BEGIN RSA " + "PRIVATE KEY-----\n",
           "[secret a rac-secret-", "app password ", "gmail: abcd efgh ijk ", "echo a | sudo ",
           "unlock-keychain -p ", "password: Abc1! "]


def test_no_text_of_20000_characters_keeps_the_patterns_busy_for_100_ms():
    # In a process of its own, so that a pattern that takes minutes fails the test
    # instead of holding it; CPU time, so that a busy computer does not.
    script = ("import json, sys, time\nfrom divan import secrets\nout = {}\n"
              "for unit in json.loads(sys.stdin.read()):\n"
              "    text = (unit * (20000 // len(unit) + 1))[:19998] + '\"x'\n"
              "    t = time.process_time(); secrets.find(text); out[unit] = time.process_time() - t\n"
              "print(json.dumps(out))")
    env = {**os.environ, "PYTHONPATH": str(Path(__file__).resolve().parents[1])}
    out = subprocess.run([sys.executable, "-c", script], env=env, input=json.dumps(HOSTILE),
                         capture_output=True, text=True, timeout=120)
    took = json.loads(out.stdout)
    assert {u: round(s * 1000) for u, s in took.items() if s >= 0.1} == {}
