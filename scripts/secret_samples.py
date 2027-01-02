"""Synthetic credential samples shared across daemon, queue, and shared-note secret tests.

Every sample is assembled from split pieces at import time so repository scans never see a
literal credential token in source files.
"""
from __future__ import annotations

_FILL = "FAKEfake0123456789abcdefghijKLMNOPqrstuvwxyz"
_PEM_TAG = "PRIVATE " + "KEY-----"
_PEM_VAL = (
    "-----BEGIN RSA " + _PEM_TAG + "\n"
    "MIIEfake" + _FILL + "\n" + _FILL + "\n"
    "-----END RSA " + _PEM_TAG
)
_PKCS8_VAL = (
    "-----BEGIN PKCS8 " + _PEM_TAG + "\n"
    "abcdef\n"
    "-----END PKCS8 " + _PEM_TAG
)

# (label, sample_text, secret_value)
SECRET_SAMPLES: tuple[tuple[str, str, str], ...] = (
    ("pem", f"key:\n{_PEM_VAL}\ndone", _PEM_VAL),
    ("pem_pkcs8", f"key:\n{_PKCS8_VAL}\ndone", _PKCS8_VAL),
    ("anthropic", "use " + "sk-ant-api03-" + _FILL[:30] + " now", "sk-ant-api03-" + _FILL[:30]),
    ("openai_proj", "use " + "sk-proj-" + _FILL[:32] + " now", "sk-proj-" + _FILL[:32]),
    ("openai_classic", "use " + "sk-" + _FILL[:24] + " now", "sk-" + _FILL[:24]),
    ("stripe_sk", "use " + "sk_" + "live_" + _FILL[:24] + " now", "sk_" + "live_" + _FILL[:24]),
    ("stripe_rk", "use " + "rk_" + "test_" + _FILL[:24] + " now", "rk_" + "test_" + _FILL[:24]),
    ("aws_akia", "use " + "AKIA" + "FAKE0123456789AB" + " now", "AKIA" + "FAKE0123456789AB"),
    ("aws_asia", "use " + "ASIA" + "FAKE0123456789AB" + " now", "ASIA" + "FAKE0123456789AB"),
    ("github_ghp", "use " + "ghp_" + _FILL[:36] + " now", "ghp_" + _FILL[:36]),
    ("github_pat", "use " + "github_pat_" + "11FAKE0123_" + _FILL[:30] + " now",
     "github_pat_" + "11FAKE0123_" + _FILL[:30]),
    ("cfpat", "use " + "cfpat-" + _FILL[:28] + " now", "cfpat-" + _FILL[:28]),
    ("google", "use " + "AIza" + _FILL[:35] + " now", "AIza" + _FILL[:35]),
    ("resend", "use " + "re_" + "Fake1234_" + _FILL[:24] + " now", "re_" + "Fake1234_" + _FILL[:24]),
    ("posthog_phc", "use " + "phc_" + _FILL[:40] + " now", "phc_" + _FILL[:40]),
    ("posthog_phx", "use " + "phx_" + _FILL[:40] + " now", "phx_" + _FILL[:40]),
    ("sentry_s", "use " + "sntrys_" + "eyJpYXQiOjE3MDB9_" + _FILL[:24] + " now",
     "sntrys_" + "eyJpYXQiOjE3MDB9_" + _FILL[:24]),
    ("sentry_u", "use " + "sntryu_" + ("0123456789abcdef" * 3) + " now",
     "sntryu_" + ("0123456789abcdef" * 3)),
    ("slack", "use " + "xoxb-" + "123456789012-" + _FILL[:24] + " now",
     "xoxb-" + "123456789012-" + _FILL[:24]),
    ("telegram", "use " + "123456789:" + "AA" + _FILL[:33] + " now",
     "123456789:" + "AA" + _FILL[:33]),
    ("jwt", "use " + "eyJhbGciOiJIUzI1NiJ9." + "eyJzdWIiOiJmYWtlIn0." + _FILL[:20] + " now",
     "eyJhbGciOiJIUzI1NiJ9." + "eyJzdWIiOiJmYWtlIn0." + _FILL[:20]),
    ("labelled_secret", 'config has "client_secret": "' + _FILL[4:24] + '" set', _FILL[4:24]),
    ("labelled_password", "login password: " + "Hunter22!", "Hunter22!"),
    ("short_password", "login password=" + "asd1", "asd1"),
    ("apppassword", "gmail app password: " + "abcd efgh ijkl mnop", "abcd efgh ijkl mnop"),
    ("unlock_keychain", "security unlock-keychain -p " + "'Asd123!'" + " login.keychain", "Asd123!"),
    ("sudo_stdin", "echo " + "Hunter9!" + " | sudo -S ls", "Hunter9!"),
)
