#!/usr/bin/env python3
"""The checks main requires are the checks CI runs, name for name.

    python3 scripts/test_required_checks.py          # the files, no network
    python3 scripts/test_required_checks.py --live   # and the ruleset GitHub has

`.github/rulesets/main.json` is the ruleset on `main`: a pull request needs one
approval and every check named in it green. GitHub matches a required check by
its *name*, the job's `name:` with the matrix filled in, and a name nothing
produces is not an error anywhere: the pull request just waits for it forever.
Renaming a job, or a matrix entry, is all it takes. So this reads the jobs out
of `.github/workflows/ci.yml` the way GitHub names them and fails when the two
lists differ in either direction: a required name no job produces, or a job
that runs on a pull request and that nothing requires.

A required check only means something if it can go red and if it runs at all,
so the workflow is also held to three things: no job or step may fail without
failing its check (`continue-on-error`), a push to main is never cancelled by
the next one (each merge is reported on by its own run), and `scripts/check.sh`,
the check a merge waits for on a Mac, has a part for every job, by the job's id.

`--live` also asks GitHub (through `gh`) for the ruleset it actually enforces,
and fails if it has drifted from the file. That needs the network and a
signed-in `gh`, so CI runs the offline half only.

To put the file on GitHub, as the repository's owner:

    gh api -X POST repos/yakubilik/divan/rulesets --input .github/rulesets/main.json
    gh api -X PUT  repos/yakubilik/divan/rulesets/<id> --input .github/rulesets/main.json

It parses the workflow with a few regular expressions rather than a YAML
library, so that it needs nothing installed; it refuses a shape it does not
understand instead of guessing at it.
"""
from __future__ import annotations

import itertools
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORKFLOW = ROOT / ".github" / "workflows" / "ci.yml"
CHECK_SH = ROOT / "scripts" / "check.sh"
#: parts of check.sh that are no job of ci.yml, and why: they need macOS
MAC_ONLY = {"people"}
RULESET = ROOT / ".github" / "rulesets" / "main.json"
REPO = "yakubilik/divan"
GITHUB_ACTIONS = 15368          # the app id GitHub Actions reports its checks under

JOB = re.compile(r"^  ([A-Za-z0-9_-]+):\s*$")
NAME = re.compile(r"^    name:\s*(.+?)\s*$")
MATRIX = re.compile(r"^      matrix:\s*$")
INCLUDE_ROW = re.compile(r"^\s*-\s*\{(.*)\}\s*$")
EXPR = re.compile(r"\$\{\{\s*matrix\.([A-Za-z0-9_]+)\s*\}\}")


class Unsupported(Exception):
    pass


def _value(raw: str) -> str:
    raw = raw.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
        return raw[1:-1]
    return raw


def _row(text: str) -> dict[str, str]:
    row = {}
    for part in text.split(","):
        if not part.strip():
            continue
        key, sep, val = part.partition(":")
        if not sep:
            raise Unsupported(f"matrix row {text!r}")
        row[key.strip()] = _value(val)
    return row


def triggers(text: str) -> set[str]:
    """The events under `on:`, which must include an unfiltered pull_request."""
    m = re.search(r"^on:\s*\n((?:[ \t]+.*\n|\s*\n)+)", text, re.M)
    if not m:
        raise Unsupported("no block-form `on:`")
    events = set()
    lines = m.group(1).splitlines()
    for i, line in enumerate(lines):
        e = re.match(r"^  ([a-z_]+):\s*(.*)$", line)
        if e:
            events.add(e.group(1))
            nested = [ln for ln in lines[i + 1:i + 4] if ln.startswith("    ")]
            if e.group(1) == "pull_request" and (e.group(2) or nested):
                raise Unsupported("pull_request is filtered; a filtered PR may never run a required check")
    return events


def check_names(text: str) -> list[str]:
    """Every check name the workflow's jobs produce, in file order."""
    if "\njobs:\n" not in text:
        raise Unsupported("no `jobs:`")
    body = text.split("\njobs:\n", 1)[1].splitlines()
    jobs: list[tuple[str, list[str]]] = []
    for line in body:
        m = JOB.match(line)
        if m:
            jobs.append((m.group(1), []))
        elif jobs:
            jobs[-1][1].append(line)
        elif line.strip() and not line.lstrip().startswith("#"):
            raise Unsupported(f"line before the first job: {line!r}")
    names = []
    for job_id, lines in jobs:
        name = next((NAME.match(ln).group(1) for ln in lines if NAME.match(ln)), None)
        name = _value(name) if name else None
        has_matrix = any(MATRIX.match(ln) for ln in lines)
        if not has_matrix:
            if name and EXPR.search(name):
                raise Unsupported(f"{job_id}: matrix expression without a matrix")
            names.append(name or job_id)
            continue
        if not name:
            raise Unsupported(f"{job_id}: a matrix job without a name")
        rows = _matrix_rows(job_id, lines)
        for row in rows:
            def fill(m: re.Match, row=row) -> str:
                if m.group(1) not in row:
                    raise Unsupported(f"{job_id}: matrix.{m.group(1)} is not in every row")
                return row[m.group(1)]
            names.append(EXPR.sub(fill, name))
    return names


def _matrix_rows(job_id: str, lines: list[str]) -> list[dict[str, str]]:
    start = next(i for i, ln in enumerate(lines) if MATRIX.match(ln))
    block = []
    for ln in lines[start + 1:]:
        if ln.strip() and len(ln) - len(ln.lstrip()) <= 6:
            break
        block.append(ln)
    keys = [ln.strip() for ln in block if ln.strip() and not ln.strip().startswith("#")]
    if not keys or keys[0] != "include:":
        raise Unsupported(f"{job_id}: only `matrix: include:` rows are understood")
    rows = []
    for ln in keys[1:]:
        m = INCLUDE_ROW.match(ln)
        if not m:
            raise Unsupported(f"{job_id}: matrix line {ln!r}")
        rows.append(_row(m.group(1)))
    if not rows:
        raise Unsupported(f"{job_id}: empty matrix")
    return rows


def required(ruleset: dict) -> list[dict]:
    rules = [r for r in ruleset.get("rules", []) if r.get("type") == "required_status_checks"]
    if len(rules) != 1:
        raise Unsupported("the ruleset needs exactly one required_status_checks rule")
    return rules[0]["parameters"]["required_status_checks"]


def problems(workflow: str, ruleset: dict) -> list[str]:
    out = []
    if "pull_request" not in triggers(workflow):
        out.append("ci.yml does not run on pull_request")
    produced = check_names(workflow)
    if len(set(produced)) != len(produced):
        out.append("two jobs produce the same check name")
    checks = required(ruleset)
    names = [c["context"] for c in checks]
    for n in names:
        if n not in produced:
            out.append(f"required, and no job in ci.yml produces it: {n!r}")
    for n in produced:
        if n not in names:
            out.append(f"runs on every pull request, and nothing requires it: {n!r}")
    for c in checks:
        if c.get("integration_id") != GITHUB_ACTIONS:
            out.append(f"{c['context']!r} is not pinned to GitHub Actions")
    rules = {r["type"]: r for r in ruleset.get("rules", [])}
    for t in ("deletion", "non_fast_forward", "pull_request"):
        if t not in rules:
            out.append(f"the ruleset has no {t} rule")
    if "pull_request" in rules and \
            rules["pull_request"]["parameters"].get("required_approving_review_count") != 1:
        out.append("a pull request should need exactly one approval")
    bypass = ruleset.get("bypass_actors", [])
    if not any(b.get("actor_type") == "RepositoryRole" and b.get("actor_id") == 5
               and b.get("bypass_mode") == "always" for b in bypass):
        # 5 is the admin role. Without it the owner's own direct pushes, the
        # queue's merges and scripts/release.py are refused.
        out.append("the admin role cannot bypass the ruleset")
    return out


def job_ids(text: str) -> list[str]:
    body = text.split("\njobs:\n", 1)[1] if "\njobs:\n" in text else ""
    return [m.group(1) for m in map(JOB.match, body.splitlines()) if m]


def check_parts(check_sh: str) -> list[str]:
    """The parts `sh scripts/check.sh` runs when it is given none."""
    m = re.search(r'^PARTS="\$\{\*:-([^}"]*)\}"', check_sh, re.M)
    if not m:
        raise Unsupported("check.sh has no default PARTS line")
    return m.group(1).split()


def counting_problems(workflow: str, check_sh: str) -> list[str]:
    """A job that cannot go red, a push run the next push cancels, a job check.sh skips."""
    out = []
    code = [ln.split("#", 1)[0] for ln in workflow.splitlines()]
    if any(re.search(r"\bcontinue-on-error\s*:", ln) for ln in code):
        out.append("a job or step has continue-on-error: its check is green whatever it did")
    conc = re.search(r"^concurrency:\s*\n((?:[ \t]+.*\n)+)", workflow, re.M)
    if conc:
        block = conc.group(1)
        cancel = re.search(r"cancel-in-progress:\s*(.+)", block)
        cancel = cancel.group(1).strip() if cancel else "false"
        if cancel == "true" or (cancel != "false" and "pull_request" not in cancel):
            out.append("cancel-in-progress is not limited to pull requests: a push to main cancels the run of the one before")
        elif cancel != "false" and "github.sha" not in block:
            out.append("the concurrency group of a push is not its own commit")
    parts = check_parts(check_sh)
    for job in job_ids(workflow):
        if job not in parts:
            out.append(f"scripts/check.sh has no part for the ci.yml job {job!r}")
    for part in parts:
        if part not in job_ids(workflow) and part not in MAC_ONLY:
            out.append(f"scripts/check.sh runs a part no ci.yml job has: {part!r}")
    return out


def self_test(workflow: str, ruleset: dict, check_sh: str = "") -> list[str]:
    """The checker fails on the mistakes it exists for, or it proves nothing."""
    bad = []
    renamed = workflow.replace('python: "3.11"', 'python: "3.12"', 1)
    if not any("3.11" in p for p in problems(renamed, ruleset)):
        bad.append("a renamed matrix entry went unnoticed")
    extra = json.loads(json.dumps(ruleset))
    required(extra).append({"context": "lint", "integration_id": GITHUB_ACTIONS})
    if not any("'lint'" in p for p in problems(workflow, extra)):
        bad.append("a required check no job produces went unnoticed")
    fewer = json.loads(json.dumps(ruleset))
    required(fewer).pop()
    if not problems(workflow, fewer):
        bad.append("a job nothing requires went unnoticed")
    open_door = json.loads(json.dumps(ruleset))
    open_door["bypass_actors"] = []
    if not any("bypass" in p for p in problems(workflow, open_door)):
        bad.append("a ruleset without the admin bypass went unnoticed")
    if check_sh:
        steps = workflow.replace("      - name: Tests\n", "      - name: Tests\n        continue-on-error: true\n", 1)
        if steps == workflow or not counting_problems(steps, check_sh):
            bad.append("a step that may fail without failing its job went unnoticed")
        cancelled = re.sub(r"cancel-in-progress:.*", "cancel-in-progress: true", workflow, count=1)
        if not any("cancel-in-progress" in p for p in counting_problems(cancelled, check_sh)):
            bad.append("a push run cancelled by the next push went unnoticed")
        shared = re.sub(r"(concurrency:\s*\n\s*group:).*", r"\1 ci-${{ github.ref }}", workflow, count=1)
        if not counting_problems(shared, check_sh):
            bad.append("every push to main sharing one concurrency group went unnoticed")
        fewer = check_sh.replace(" ustabasi ", " ", 1)
        if fewer == check_sh or not any("'ustabasi'" in p for p in counting_problems(workflow, fewer)):
            bad.append("a ci.yml job check.sh does not run went unnoticed")
    filtered = workflow.replace("  pull_request:\n", "  pull_request:\n    paths: [daemon/**]\n", 1)
    try:
        problems(filtered, ruleset)
        bad.append("a path-filtered pull_request went unnoticed")
    except Unsupported:
        pass
    return bad


def live(ruleset: dict) -> list[str]:
    def gh(path: str):
        return json.loads(subprocess.run(["gh", "api", path], check=True,
                                         capture_output=True, text=True).stdout)
    found = [r for r in gh(f"repos/{REPO}/rulesets") if r["name"] == ruleset["name"]]
    if not found:
        return [f"GitHub has no ruleset named {ruleset['name']!r}"]
    have = gh(f"repos/{REPO}/rulesets/{found[0]['id']}")
    out = []
    for key in ("target", "enforcement", "conditions"):
        if have.get(key) != ruleset[key]:
            out.append(f"{key}: GitHub has {have.get(key)!r}")
    norm = lambda bs: sorted((b["actor_type"], b["actor_id"], b["bypass_mode"]) for b in bs)
    if norm(have.get("bypass_actors") or []) != norm(ruleset["bypass_actors"]):
        out.append(f"bypass_actors: GitHub has {have.get('bypass_actors')!r}")
    mine = {r["type"]: r.get("parameters") for r in ruleset["rules"]}
    theirs = {r["type"]: r.get("parameters") for r in have.get("rules", [])}
    if set(mine) != set(theirs):
        out.append(f"rules: GitHub has {sorted(theirs)}, the file {sorted(mine)}")
    for t, params in mine.items():
        for k, v in (params or {}).items():
            got = (theirs.get(t) or {}).get(k)
            if isinstance(v, list) and isinstance(got, list):
                same = sorted(map(json.dumps, v)) == sorted(map(json.dumps, got))
            else:
                same = got == v
            if not same:
                out.append(f"{t}.{k}: GitHub has {got!r}")
    return out


def main(argv: list[str]) -> int:
    workflow = WORKFLOW.read_text(encoding="utf-8")
    ruleset = json.loads(RULESET.read_text(encoding="utf-8"))
    check_sh = CHECK_SH.read_text(encoding="utf-8")
    bad = self_test(workflow, ruleset, check_sh)
    for b in bad:
        print(f"self-test: {b}")
    found = problems(workflow, ruleset) + counting_problems(workflow, check_sh)
    for p in found:
        print(p)
    if "--live" in argv:
        drift = live(ruleset)
        for d in drift:
            print(f"live: {d}")
        found += drift
    if bad or found:
        return 1
    names = check_names(workflow)
    print(f"{len(names)} required check(s), every one a job in ci.yml:")
    for n in names:
        print(f"  {n}")
    print(f"each can fail its check, no push to main cancels another, and scripts/check.sh "
          f"runs every job: {' '.join(check_parts(check_sh))}")
    if "--live" in argv:
        print("and GitHub enforces the same ruleset")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
