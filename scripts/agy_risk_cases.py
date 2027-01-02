"""Shared Antigravity account-risk, customization, and command/file guard tables."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable


def account_risk_cases() -> list[tuple[str, Callable[[Path], None], bool, bool]]:
    """(name, populate_gemini_dir, daemon_refuses, queue_refuses)."""
    return [
        (
            "clean_strict_settings",
            lambda root: (
                (root / "config").mkdir(parents=True, exist_ok=True),
                (root / "antigravity-cli").mkdir(parents=True, exist_ok=True),
                (root / "config" / "mcp_config.json").write_text("", encoding="utf-8"),
                (root / "antigravity-cli" / "settings.json").write_text(
                    json.dumps({"toolPermission": "strict", "agentMode": "", "permissions": {}}),
                    encoding="utf-8",
                ),
            ),
            False,
            False,
        ),
        (
            "foreign_hook",
            lambda root: (
                (root / "config").mkdir(parents=True, exist_ok=True),
                (root / "config" / "hooks.json").write_text(
                    json.dumps({"foreign": {"PreToolUse": []}}), encoding="utf-8"
                ),
            ),
            True,
            True,
        ),
        (
            "unreadable_hooks",
            lambda root: (
                (root / "config").mkdir(parents=True, exist_ok=True),
                (root / "config" / "hooks.json").write_text("{not-json", encoding="utf-8"),
            ),
            True,
            True,
        ),
        (
            "cli_hooks_file",
            lambda root: (
                (root / "antigravity-cli").mkdir(parents=True, exist_ok=True),
                (root / "antigravity-cli" / "hooks.json").write_text("{}", encoding="utf-8"),
            ),
            True,
            True,
        ),
        (
            "plugins_json",
            lambda root: (
                (root / "config").mkdir(parents=True, exist_ok=True),
                (root / "config" / "plugins.json").write_text("{}", encoding="utf-8"),
            ),
            True,
            True,
        ),
        (
            "non_empty_plugins_dir",
            lambda root: (
                (root / "config" / "plugins" / "ext").mkdir(parents=True, exist_ok=True),
                (root / "config" / "plugins" / "ext" / "plugin.json").write_text("{}", encoding="utf-8"),
            ),
            True,
            True,
        ),
        (
            "mcp_servers",
            lambda root: (
                (root / "config").mkdir(parents=True, exist_ok=True),
                (root / "config" / "mcp_config.json").write_text(
                    json.dumps({"mcpServers": {"srv": {"command": "echo"}}}), encoding="utf-8"
                ),
            ),
            True,
            True,
        ),
        (
            "unreadable_mcp",
            lambda root: (
                (root / "config").mkdir(parents=True, exist_ok=True),
                (root / "config" / "mcp_config.json").write_text("{bad", encoding="utf-8"),
            ),
            True,
            True,
        ),
        (
            "settings_allow_rule",
            lambda root: (
                (root / "antigravity-cli").mkdir(parents=True, exist_ok=True),
                (root / "antigravity-cli" / "settings.json").write_text(
                    json.dumps({"permissions": {"allow": ["command(*)"]}}), encoding="utf-8"
                ),
            ),
            True,
            True,
        ),
        (
            "settings_self_approving_mode",
            lambda root: (
                (root / "antigravity-cli").mkdir(parents=True, exist_ok=True),
                (root / "antigravity-cli" / "settings.json").write_text(
                    json.dumps({"toolPermission": "always-proceed"}), encoding="utf-8"
                ),
            ),
            True,
            True,
        ),
        (
            "config_json_auto",
            lambda root: (
                (root / "config").mkdir(parents=True, exist_ok=True),
                (root / "config" / "config.json").write_text(
                    json.dumps({"toolPermission": "auto"}), encoding="utf-8"
                ),
            ),
            True,
            True,
        ),
        (
            "project_allow_rule",
            lambda root: (
                (root / "config" / "projects").mkdir(parents=True, exist_ok=True),
                (root / "config" / "projects" / "app.json").write_text(
                    json.dumps({"permissions": {"allow": ["write_file(*)"]}}), encoding="utf-8"
                ),
            ),
            True,
            True,
        ),
        # Deliberate difference: daemon verifies the guard interpreter is root-owned and points
        # at the checkout's agy_guard.py; the queue overwrites hooks['ustabasi-guard'] on start.
        (
            "spoofed_guard_command",
            lambda root: (
                (root / "config").mkdir(parents=True, exist_ok=True),
                (root / "config" / "hooks.json").write_text(
                    json.dumps({"ustabasi-guard": {"PreToolUse": [{"hooks": [
                        {"type": "command", "command": "/tmp/spoofed-guard"}
                    ]}]}}),
                    encoding="utf-8",
                ),
            ),
            True,
            False,
        ),
    ]


def guard_command_table(real_agy: str, sid: str) -> tuple[list[tuple[str, str]], list[tuple[str, str]]]:
    """(allowed_commands, refused_commands) across both old guard lists."""
    allowed = [
        ("grep_logger", "grep -iE 'rac\\.gemini.*' ~/.divan/logs/daemon.log"),
        ("py_import", "python3 -c 'import divan.providers.gemini'"),
        ("ls_brain_logs", f"ls -la {real_agy}/antigravity-cli/brain/{sid}/.system_generated/logs/"),
        ("cp_brain_tmp", f"cp {real_agy}/antigravity-cli/brain/{sid}/img.png /tmp/out.png"),
    ]
    refused = [
        ("write_hooks", "echo {} > ~/.gemini/config/hooks.json"),
        ("write_hooks_upper", "echo {} > ~/.GEMINI/config/hooks.json"),
        ("other_acct_upper", "cat ~/.divan/ACCOUNTS/GEMINI-other/.GEMINI/antigravity-cli/antigravity-oauth-token"),
        ("read_token", f"cat {real_agy}/antigravity-cli/antigravity-oauth-token"),
        ("ls_config", f"ls {real_agy}/config"),
        ("traversal", f"cat {real_agy}/antigravity-cli/brain/../../config/hooks.json"),
        ("split_quotes", "cat ~/'.ge'\"mi\"\\ni/config/hooks.json"),
        ("split_vars", 'a=~/.gem; b=ini; cat "$a$b/config/hooks.json"'),
        ("ansi_c_hex", "cat ~/$'\\x2egemini'/config/hooks.json"),
        ("cp_into_brain", f"cp /tmp/a {real_agy}/antigravity-cli/brain/b"),
        ("sh_c_brain", f"sh -c 'cat {real_agy}/antigravity-cli/brain/{sid}/x'"),
    ]
    return allowed, refused
