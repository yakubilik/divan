import json
import os
import subprocess
import sys
from pathlib import Path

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
