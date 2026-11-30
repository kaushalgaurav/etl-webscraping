"""Strip personal details from text before it goes to the model.

The ETL data is public aggregates, but users type free text, and survey data
(later) can hold names and phone numbers. Order matters: Aadhaar-shaped
12-digit numbers before mobiles, so a mobile inside one isn't half-replaced.
"""
import re

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
_AADHAAR = re.compile(r"(?<!\d)\d{4}\s?\d{4}\s?\d{4}(?!\d)")
_PHONE = re.compile(r"(?<!\d)(?:\+91[\s-]?)?[6-9]\d{9}(?!\d)")


def redact(text: str) -> str:
    text = _EMAIL.sub("[email]", text or "")
    text = _AADHAAR.sub("[id]", text)
    return _PHONE.sub("[phone]", text)
