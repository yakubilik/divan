"""The catalog's model choices and the limits a provider can enforce."""
import math

from ..errors import Err


def model_effort(catalog: dict, model: str, effort, *, strict: bool = False) -> str | None:
    # An older version a picker keeps under More is as much a choice as the rest.
    row = next((m for m in catalog["models"] + catalog.get("older_models", [])
                if isinstance(model, str) and model in (m["id"], m.get("model_id"))), None)
    if row is None:
        if strict:
            raise Err("unknown_model", "That model is not in this tool's catalog.")
        # A saved model may have left the catalog. Keep it usable, without
        # inventing capabilities that the current catalog does not report.
        return None
    efforts = row.get("efforts", catalog.get("efforts", []))
    if not efforts:
        # Older clients submit their hidden tool-wide effort for Haiku too.
        return None
    if effort is not None and effort not in efforts and strict:
        raise Err("unknown_effort", "That model does not support this effort level.")
    if effort in efforts:
        return effort
    default = row.get("default_effort")
    return default if default in efforts else ("high" if "high" in efforts else next(iter(efforts), None))


def validate_limits(provider: str, fields: dict, *, previous: dict | None = None) -> None:
    for key in ("max_turns", "max_budget_usd"):
        value = fields.get(key)
        if value is None:
            continue
        try:
            valid = (not isinstance(value, bool) and isinstance(value, (int, float))
                     and math.isfinite(value) and value > 0
                     and (key != "max_turns" or isinstance(value, int) and value <= 2**63 - 1))
        except OverflowError:
            valid = False
        if provider != "claude":
            # Older clients echo saved caps on every settings edit. They are
            # inert on this tool; only an unchanged, well-typed echo is safe.
            if (valid and previous is not None and value == previous.get(key)):
                fields.pop(key)
                continue
            raise Err("unsupported_limits", "This tool cannot enforce turn or budget limits.")
        if not valid:
            raise Err("invalid_limit", "Limits must be positive finite numbers; turns must be an integer.")
        if key == "max_budget_usd":
            fields[key] = float(value)
