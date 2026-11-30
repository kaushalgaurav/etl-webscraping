"""Redaction before text goes to the model (Plan 2, Task 2)."""
from app.llm.redact import redact


def test_redact():
    assert redact("call 9876543210 or a@b.in, id 1234 5678 9012") == \
        "call [phone] or [email], id [id]"


def test_redact_plus91_and_leaves_kpi_values():
    assert redact("+91 98765 43210? no: +91-9876543210") == "+91 98765 43210? no: [phone]"
    assert redact("Population 12,34,567 in 2024-2025") == "Population 12,34,567 in 2024-2025"
