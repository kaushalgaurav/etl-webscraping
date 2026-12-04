"""Colours for marks (text colours belong to the portal's theme)."""
SEQUENTIAL = ["#cce3fd", "#9dc8f7", "#6aabf1", "#338ced", "#2370cd", "#1757ac", "#0e3d7e"]
DIVERGING = ["#c42a2b", "#f19b9b", "#efefef", "#84b9f3", "#1757ac"]
GOOD, BAD, NEUTRAL, ACCENT, ACCENT_LIGHT = "#0aac23", "#dc3c3d", "#9c9c9c", "#257de0", "#84b9f3"
HIGHLIGHT = "#f2a600"
PALETTE = [ACCENT, "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
EMPTY = "#efefef"
DARK_TEXT, LIGHT_TEXT = "#191919", "#ffffff"


def _channel(c: float) -> float:
    c /= 255
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def luminance(hex_colour: str) -> float:
    h = hex_colour.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * _channel(r) + 0.7152 * _channel(g) + 0.0722 * _channel(b)


def label_on(fill: str) -> str:
    """Label colour for text drawn inside a filled mark."""
    return LIGHT_TEXT if luminance(fill) < 0.4 else DARK_TEXT


def sequential_at(score: float) -> str:
    """A SEQUENTIAL step for a 0-100 score."""
    i = min(len(SEQUENTIAL) - 1, max(0, int(score / 100 * len(SEQUENTIAL))))
    return SEQUENTIAL[i]
