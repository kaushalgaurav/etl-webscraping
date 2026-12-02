"""Number formatting shared by insight sentences, the JSON and the PDF."""
import math

MISSING = "—"


def missing(value) -> bool:
    return value is None or (isinstance(value, float) and math.isnan(value))


def indian_grouping(number: int) -> str:
    sign, digits = ("-" if number < 0 else ""), str(abs(int(number)))
    if len(digits) <= 3:
        return sign + digits
    head, tail = digits[:-3], digits[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return sign + ",".join(groups + [tail])


def is_percent(unit: str | None) -> bool:
    return (unit or "").strip() == "%"


def value(v, unit: str | None = None, *, short: bool = False) -> str:
    """A figure as people read it: 93.8%, 1,438, 116.24 Cr (short=True)."""
    if missing(v):
        return MISSING
    v = float(v)
    if is_percent(unit):
        return f"{v:.1f}%"
    if short and abs(v) >= 1e7:
        return f"{v / 1e7:.2f} Cr"
    if short and abs(v) >= 1e5:
        return f"{v / 1e5:.2f} L"
    if v.is_integer() or abs(v) >= 1000:
        return indian_grouping(round(v))
    return f"{v:.2f}" if abs(v) < 10 else f"{v:.1f}"


def change(delta, unit: str | None, change_kind: str | None) -> str:
    """+0.9 pts for a percentage, +6.2% for anything else."""
    if missing(delta):
        return MISSING
    delta = round(float(delta), 1) + 0.0  # no "-0.0"
    sign = "+" if delta > 0 else ""
    if change_kind == "pp":
        return f"{sign}{delta:.1f} pts"
    return f"{sign}{delta:.1f}%"
