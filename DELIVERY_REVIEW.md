# Delivery review disposition

Scope: core D05, D06, D10, D11, D12 and D14, including both issues in
`divan-review-20261202/remediation/delivery/review-1.json` and the outstanding
D10 issue in `remediation/delivery/review-2.json`. The original worker
report (`remediation/delivery/result.md`) and the cited sections of `core.md`
were read. Existing worker changes were retained and checked against callers.

## Dispositions and evidence

**D05 / review issue 1 (P1): fixed.** Local `running` state is no longer treated
as proof that an idle CLI completed the delivery. Each provider attempt gets a
fresh identity, recorded in SQLite before submission and carried as a native
Claude message UUID or Codex request ID. The holder records identities at its
pipe write and moves them to completion receipts when that turn ends. Attach
reconciles only matching identities. Unclaimed messages return to pending,
without spending a recovery attempt; startup adopts these pending rows too.
Loss or failed attachment of an idle holder also produces a recovery plan.

- `test_idle_holder_cannot_complete_an_unclaimed_delivery_across_restarts`:
  both before-run and provider-setup checkpoints survive three consecutive
  restarts after a previous completed turn. The new message remains unfinished,
  retains its original acknowledgement, and eventually executes exactly once.
- `test_restart_reattaches_a_receipted_delivery_without_resending`:
  both active and completed matching receipts survive reopening SQLite; retrying
  the client ID does not submit the prompt again.
- `test_holder_receipt_owns_only_its_matching_delivery` and
  `test_idle_holder_loss_or_failed_attach_preserves_unfinished_work`:
  unrelated deliveries remain executable, including failed/missing holders.
- `test_delivery_receipts.py`: actual SDK serialization and Codex response
  dispatch drive the holder through an in-memory pipe. Both dialects preserve
  native identities; failed writes create no receipt; unrelated Codex errors
  cannot complete a request. Codex start notifications preserve its native turn
  ID for a returning provider.

**D06: retained and verified.** `test_concurrent_first_message_claims_before_routing`
observes one routing call, one provider call and one user event for two concurrent
sends. `test_failed_preparation_retries_the_existing_message` reuses the durable
row. `test_restart_deduplication_has_no_timeline_lookback` verifies persistence
past 220 later messages and the SQLite uniqueness constraint. Cancellation of a
duplicate waiter does not cancel the original sender.

**D10 / review-2 issue (P2): fixed.** The session now passes its persistent Stop
event into each provider attempt, including replacement providers. Claude and
Codex check it after connection setup and before submitting the prompt. Claude
also retains interrupts received before a client exists, resets the previous
turn's interrupt flag before connecting, and checks cancellation after its
internal reconnect. Public `run()` signatures are unchanged; standalone callers
can omit the optional signal. Connection setup can finish, but a stopped attempt
returns `stop_reason=interrupted` without submitting a new query.

- `test_stop_during_real_provider_connection_prevents_submission`: **six cases**
  use the actual Claude/Codex `run()` methods, dummy connections and temporary
  SQLite. The four auth/quota retry cases keep the submission count at one
  after `chat.interrupt` returns and connection setup is released. The two
  initial-connection cases keep it at zero. Every case also verifies durable
  cancellation of the active and queued deliveries, idle status, an interrupted
  result, no resend of the cancelled client ID and successful fresh work.
- `test_claude_stop_survives_internal_reconnect`: **two cases** independently
  verify the session Stop signal and direct provider interrupt. Neither queries
  the reconnected dummy client or starts draining an unsubmitted turn.
- Existing auth/quota delay and provider-rebuild Stop tests still pass, as do
  the before-provider-call checkpoint and durable queue cancellation checks.

**D11: retained and verified.** `test_second_restart_keeps_transferred_queue_and_long_turn`
preserves both deliveries after 450 tool events. `test_completed_turn_does_not_consume_queued_delivery`
recovers only the second message after the first completes. Repeated-crash tests
cap replay of started work without discarding unstarted queued work.

**D12: retained and verified.** `test_new_request_waits_for_startup_handoff`
observes old-before-new provider calls. `test_a_slow_recovery_does_not_block_an_unrelated_chat`
finishes another chat before releasing the recovery barrier. Busy-session
recovery reports adoption counts and does not enqueue a delivery twice.

**D14: retained and verified.** Multiple-approval and timeout tests keep
`awaiting_approval` until the last outstanding request resolves. Notify failure,
broadcast failure and cancellation all clear pending futures and input records.

**Review issue 2 (P2): fixed.** The `Host` in `scripts/test_secrets.py` now supplies
the recovery boundary, database and per-chat send locks used by the real handler.
Its isolated dummy `send_path()` passes all four existing assertions: stored
placeholders, no dummy key in SQLite, placeholder-only provider input, and one
FakeKeychain entry. No real keychain operation was used for this check.

## Verification

Focused offline suite: **76 passed, 2 skipped** on Python 3.12.13, with the main
daemon's `.venv312/bin/python`, this worktree on `PYTHONPATH`, temporary
SQLite/home directories and dummy connections/providers. The eight new Stop
cases also passed independently (**8 passed, 40 deselected**).

```sh
PYTHONPATH="$PWD/daemon" DIVAN_LANG_DIR=/nonexistent python -m pytest -q -rs \
  daemon/tests/test_delivery_receipts.py daemon/tests/test_delivery_review.py \
  daemon/tests/test_held_takeback_fails.py daemon/tests/test_restart_holds_sends.py \
  daemon/tests/test_approval_expiry.py daemon/tests/test_auth_retry_crash.py \
  daemon/tests/test_limit_result_moves.py daemon/tests/test_auth_hold.py
```

The two real-relay/dummy-CLI cases initially failed to start because the managed
sandbox rejects local Unix socket binding (`PermissionError: Operation not
permitted`). They now detect that restriction before launching subprocesses and
report an explicit skip. End-to-end relay execution is therefore **not verified
in this environment**. The SDK serializer, provider request/notification handling,
holder receipt transitions and database restart handling were exercised offline.

Additionally, the existing session script's 11 dummy scenarios passed: idle
settings, mid-turn settings, ownership switching, update routing, lost-session
recap, long history, FIFO queue, queue Stop, completion notification, list status
and quota retry. The secrets script's dummy `send_path()` passed separately.
These checks stubbed naming, recaps, reviews and usage reads, used a temporary
Claude memory directory, and ran only the FakeKeychain `send_path()` portion
of the secrets script. `git diff --check` is clean; the repository audit reports
zero findings.

Caller compatibility checked: WebSocket `chat.send`, delegated sends, internal
queue notices, voice sends, startup recovery, held delivery and provider retries.
Public provider method signatures and chat acknowledgements stay compatible.
Older holders without receipts retain uncertain work for retry; no new delivery
is silently completed from an unrelated idle status. Legacy timeline migration
remains covered. Provider death can still require replay of external effects;
the protocol documents that boundary rather than promising exactly-once effects.

No live service, real provider, exploit or vulnerability reproduction was used.
Changes are confined to this worktree. No commit, push or merge was performed.
