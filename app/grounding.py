"""Checks an answer against the data it was built from. A figure the data does not contain is flagged, never trusted."""
from __future__ import annotations

import re

MONEY = re.compile(r"(?:₦|NGN\s?|\bN(?=\d))\s?(\d[\d,]*(?:\.\d+)?)\s?(billion|million|thousand|bn|m|k)?\b", re.IGNORECASE)
PERCENT = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s?%")
KILOS = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s?kg\b", re.IGNORECASE)
SCALE = {"billion": 1e9, "bn": 1e9, "million": 1e6, "m": 1e6, "thousand": 1e3, "k": 1e3}


def numbers_in(obj, out: list[float] | None = None) -> list[float]:
    out = [] if out is None else out
    if isinstance(obj, bool):
        return out
    if isinstance(obj, (int, float)):
        out.append(float(obj))
    elif isinstance(obj, dict):
        for v in obj.values():
            numbers_in(v, out)
    elif isinstance(obj, list):
        for v in obj:
            numbers_in(v, out)
    elif isinstance(obj, str):
        for m in re.finditer(r"\d[\d,]*(?:\.\d+)?", obj):
            try:
                out.append(float(m.group(0).replace(",", "")))
            except ValueError:
                pass
    return out


def _decimals(s: str) -> int:
    return len(s.split(".")[1]) if "." in s else 0


def claims(text: str) -> list[dict]:
    found = []
    for m in MONEY.finditer(text):
        raw, scale = m.group(1), (m.group(2) or "").lower()
        v = float(raw.replace(",", ""))
        mult = SCALE.get(scale, 1)
        half_unit = (mult * 10 ** -_decimals(raw)) / 2 if scale else max(0.5, abs(v) * 0.005)
        found.append({"text": m.group(0).strip(), "value": v * mult, "tol": half_unit + 0.5, "kind": "money"})
    for m in PERCENT.finditer(text):
        raw = m.group(1)
        found.append({"text": m.group(0), "value": float(raw.replace(",", "")), "tol": 10 ** -_decimals(raw) / 2 + 0.05, "kind": "percent"})
    for m in KILOS.finditer(text):
        raw = m.group(1)
        v = float(raw.replace(",", ""))
        found.append({"text": m.group(0), "value": v, "tol": max(0.06, 10 ** -_decimals(raw) / 2, abs(v) * 0.005), "kind": "kg"})
    return found


def unverified(text: str, data_numbers: list[float]) -> list[str]:
    """Figures in the text that match nothing in the data (to the precision they were written with). Amounts are compared in naira."""
    bad = []
    for c in claims(text):
        v = c["value"]
        if any(abs(v - n) <= c["tol"] for n in data_numbers) or (c["kind"] == "percent" and v in (0, 100)):
            continue
        bad.append(c["text"])
    return list(dict.fromkeys(bad))
