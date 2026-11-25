"""Run the assistant's evaluation questions against the REAL model and a real database.

Costs money (Bedrock tokens) and reads the database configured in .env; it
creates conversations and pending actions there (nothing is approved). Never
run by pytest.

    venv/bin/python scripts/run_agent_eval.py --survey 1 [--partner 3] [--limit 5]
"""
import argparse
import sys
import time
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.session import SessionLocal  # noqa: E402
from app.models import AgentMessage, LlmCall  # noqa: E402
from app.modules.agent import capabilities  # noqa: E402,F401
from app.modules.agent.loop import handle_message  # noqa: E402
from app.modules.agent.scope import AgentScope  # noqa: E402

QUESTIONS = Path(__file__).resolve().parents[1] / "tests" / "agent_eval" / "questions.yaml"
# gpt-oss-120b on Bedrock Mumbai, USD per million tokens (check current pricing).
PRICE_IN, PRICE_OUT = 0.15, 0.60


def check(item: dict, reply, tools_called: set[str]) -> list[str]:
    problems = []
    expected = set(item.get("expect_tools") or [])
    if expected and not expected & tools_called:
        problems.append(f"expected one of {sorted(expected)}, called {sorted(tools_called) or 'none'}")
    for word in item.get("expect_in_answer") or []:
        if word.lower() not in reply.text.lower():
            problems.append(f"answer lacks '{word}'")
    want = item.get("expect_action")
    got = None
    if reply.pending_action:
        from app.models import AgentAction
        db = SessionLocal()
        try:
            action = db.get(AgentAction, reply.pending_action["id"])
            got = action.action_type if action else None
        finally:
            db.close()
    if want and got != want:
        problems.append(f"expected action {want}, got {got}")
    if not want and got and item.get("expect_tools") == []:
        problems.append(f"proposed {got} where nothing should change")
    return problems


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--survey", type=int, required=True)
    parser.add_argument("--partner", type=int, default=None)
    parser.add_argument("--limit", type=int, default=None)
    args = parser.parse_args()
    items = yaml.safe_load(QUESTIONS.read_text(encoding="utf-8"))[: args.limit]
    started = time.time()
    db = SessionLocal()
    passed = 0
    try:
        for n, item in enumerate(items, 1):
            scope = AgentScope(partner_id=args.partner, user_id="agent-eval",
                               survey_id=item.get("survey_id") or args.survey)
            try:
                reply = handle_message(db, scope, item["question"])
            except Exception as exc:  # noqa: BLE001
                print(f"[{n:2}] ERROR {item['question']}\n      {exc}")
                continue
            tools = {m.tool_name for m in db.query(AgentMessage)
                     .filter(AgentMessage.conversation_id == reply.conversation_id,
                             AgentMessage.role == "tool")}
            problems = check(item, reply, tools)
            passed += not problems
            print(f"[{n:2}] {'PASS' if not problems else 'FAIL'} {item['question']}")
            for problem in problems:
                print(f"      - {problem}")
            print(f"      > {reply.text[:200]!r}")
        calls = db.query(LlmCall).filter(LlmCall.created_at >= _since(started)).all()
    finally:
        db.close()
    tokens_in = sum(c.input_tokens for c in calls)
    tokens_out = sum(c.output_tokens for c in calls)
    cost = tokens_in / 1e6 * PRICE_IN + tokens_out / 1e6 * PRICE_OUT
    print(f"\n{passed}/{len(items)} passed; {len(calls)} model calls, {tokens_in:,} in / "
          f"{tokens_out:,} out tokens ≈ ${cost:.4f}")
    return 0 if passed == len(items) else 1


def _since(epoch: float):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(epoch, tz=timezone.utc)


if __name__ == "__main__":
    raise SystemExit(main())
