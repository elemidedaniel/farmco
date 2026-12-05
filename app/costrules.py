"""How the farm's general costs (wages, electricity, structures ...) are shared across departments.

weight  - by the live weight each department carries (right for feed and medicine)
heads   - by the number of animals / birds / fish (right for wages and anything that follows the work)
equal   - the same for every department that has stock on the farm (right for a shared meter or fence)
percent - the owner's own percentages per department
"""
from __future__ import annotations

import json

from sqlalchemy.orm import Session

from . import pricing
from .errors import BusinessError

CHOICES = {"weight": "By weight carried", "heads": "By number of animals", "equal": "Equally", "percent": "By my percentages"}
DEFAULT_RULES = {"feed": "weight", "vet": "weight", "packaging": "weight", "other": "weight", "labour": "heads", "transport": "heads",
                 "sorting": "heads", "utilities": "equal", "equipment": "equal", "structure": "equal", "chicks": "weight", "purchase_stock": "weight"}


def _load(db: Session, key: str) -> dict:
    try:
        v = json.loads(pricing.get_setting(db, key) or "{}")
        return v if isinstance(v, dict) else {}
    except ValueError:
        return {}


def load(db: Session) -> tuple[dict, dict]:
    """(rule for every category, percent per department id)."""
    rules = {**DEFAULT_RULES, **{k: v for k, v in _load(db, "split_rules").items() if v in CHOICES}}
    pct = {}
    for k, v in _load(db, "dept_percent").items():
        try:
            if float(v) > 0:
                pct[int(k)] = float(v)
        except (TypeError, ValueError):
            pass
    return rules, pct


def save(db: Session, rules: dict, percent: dict) -> None:
    from .production import EXPENSE_CATEGORIES

    clean = {}
    for cat, rule in rules.items():
        if cat not in EXPENSE_CATEGORIES or rule not in CHOICES:
            raise BusinessError(f"Unknown cost type or rule: {cat} / {rule}.")
        clean[cat] = rule
    pc = {}
    for dept, v in percent.items():
        try:
            x = float(v)
        except (TypeError, ValueError):
            raise BusinessError("Percentages must be numbers.")
        if x < 0 or x > 100:
            raise BusinessError("A percentage must be between 0 and 100.")
        if x > 0:
            pc[str(int(dept))] = x
    if any(r == "percent" for r in clean.values()) and pc and abs(sum(pc.values()) - 100) > 0.5:
        raise BusinessError(f"The department percentages add up to {sum(pc.values()):g}. They must add up to 100.")
    pricing.set_setting(db, "split_rules", json.dumps(clean))
    pricing.set_setting(db, "dept_percent", json.dumps(pc))
