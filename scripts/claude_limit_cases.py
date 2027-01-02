"""Shared Claude plan-window cases exercised against both daemon pool and queue preflight."""
from __future__ import annotations

HOUR = 3600


def limit_cases(now: float) -> list[dict]:
    """Rows of (name, windows, pool_settings, queue_threshold, pool_blocked, queue_blocked, expected_until).

    Every case refused by either the daemon pool or the queue's pre-flight limit check must be
    refused by the queue's unified pre-flight guard (queue_blocked is True whenever pool_blocked
    or old_queue_blocked was True).
    """
    return [
        {
            "name": "healthy_fraction",
            "windows": [{"window": "five_hour", "status": "allowed", "utilization": 0.45,
                         "resets_at": now + HOUR, "at": now}],
            "pool": {},
            "queue_threshold": 0.90,
            "pool_blocked": False,
            "queue_blocked": False,
            "until": None,
        },
        {
            "name": "healthy_percentage_normalized",
            "windows": [{"window": "five_hour", "status": "allowed", "utilization": 40.0,
                         "resets_at": now + HOUR, "at": now}],
            "pool": {},
            "queue_threshold": 0.90,
            "pool_blocked": False,
            "queue_blocked": False,
            "until": None,
        },
        {
            "name": "full_percentage_normalized",
            "windows": [{"window": "five_hour", "status": "allowed", "utilization": 99.0,
                         "resets_at": now + HOUR, "at": now}],
            "pool": {},
            "queue_threshold": 0.90,
            "pool_blocked": True,
            "queue_blocked": True,
            "until": now + HOUR,
        },
        {
            "name": "queue_headroom_line_0_92",
            "windows": [{"window": "seven_day", "status": "allowed_warning", "utilization": 0.92,
                         "resets_at": now + 2 * HOUR, "at": now}],
            "pool": {},
            "queue_threshold": 0.90,
            "pool_blocked": False,
            "queue_blocked": True,
            "until": now + 2 * HOUR,
        },
        {
            "name": "per_model_weekly_opus_rejected",
            "windows": [
                {"window": "five_hour", "status": "allowed", "utilization": 0.20,
                 "resets_at": now + HOUR, "at": now},
                {"window": "seven_day_opus", "status": "rejected", "utilization": 1.0,
                 "resets_at": now + 24 * HOUR, "at": now},
            ],
            "pool": {},
            "queue_threshold": 0.90,
            "pool_blocked": True,
            "queue_blocked": True,
            "until": now + 24 * HOUR,
        },
        {
            "name": "per_model_weekly_sonnet_over_threshold",
            "windows": [{"window": "seven_day_sonnet", "status": "allowed_warning", "utilization": 0.995,
                         "resets_at": now + 12 * HOUR, "at": now}],
            "pool": {},
            "queue_threshold": 0.90,
            "pool_blocked": True,
            "queue_blocked": True,
            "until": now + 12 * HOUR,
        },
        {
            "name": "millisecond_future_reset_normalized",
            "windows": [{"window": "five_hour", "status": "rejected", "utilization": 1.0,
                         "resets_at": int((now + 3 * HOUR) * 1000), "at": now}],
            "pool": {},
            "queue_threshold": 0.90,
            "pool_blocked": True,
            "queue_blocked": True,
            "until": now + 3 * HOUR,
        },
        {
            "name": "millisecond_expired_reset_ignored",
            "windows": [{"window": "five_hour", "status": "rejected", "utilization": 1.0,
                         "resets_at": int((now - 60) * 1000), "at": now - 120}],
            "pool": {},
            "queue_threshold": 0.90,
            "pool_blocked": False,
            "queue_blocked": False,
            "until": None,
        },
        {
            "name": "strict_never_blocks_active_overage_spending",
            "windows": [{"window": "five_hour", "status": "allowed", "utilization": 0.35,
                         "resets_at": now + 2 * HOUR, "at": now,
                         "overage_status": "allowed", "is_using_overage": True,
                         "using_overage_until": now + 2 * HOUR}],
            "pool": {"use_overage": "never"},
            "queue_threshold": 0.90,
            "pool_blocked": True,
            "queue_blocked": True,
            "until": now + 2 * HOUR,
        },
        {
            "name": "strict_never_reserve_margin_below_0_90",
            "windows": [{"window": "five_hour", "status": "allowed", "utilization": 0.86,
                         "resets_at": now + HOUR, "at": now}],
            "pool": {"use_overage": "never", "reserve": 0.10},
            "queue_threshold": 0.90,
            "pool_blocked": True,
            "queue_blocked": True,
            "until": now + HOUR,
        },
        {
            "name": "overage_allowance_itself_rejected",
            "windows": [
                {"window": "five_hour", "status": "rejected", "utilization": 1.0,
                 "resets_at": now + 4 * HOUR, "at": now, "overage_status": "allowed"},
                {"window": "overage", "status": "rejected", "utilization": 1.0,
                 "resets_at": now + 8 * HOUR, "at": now, "overage_status": "allowed"},
            ],
            "pool": {"use_overage": "account"},
            "queue_threshold": 0.90,
            "pool_blocked": True,
            "queue_blocked": True,
            "until": now + 4 * HOUR,
        },
    ]
