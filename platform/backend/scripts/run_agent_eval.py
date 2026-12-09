"""Run the assistant's evaluation questions against the REAL model and a real database.

Costs money (Bedrock tokens) and reads the database configured in .env; it
creates conversations and pending actions there (nothing is approved). Never
run by pytest.

    venv/bin/python scripts/run_agent_eval.py --survey 1 [--limit 5]
    venv/bin/python scripts/run_agent_eval.py --files tests/agent_eval/generated/survey_101.yaml \
        [--types ranking filter] [--per-type 3] [--out results.json] [--dry-run]

Generated cases (scripts/generate_agent_tests.py) are scored by agent/evaluation/check.py;
PLATFORM_AGENT_DATA_TOOLS=lookups|query picks which way Nima answers, to compare the two.
"""
import argparse
import json
import sys
import time
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.session import SessionLocal  # noqa: E402
from app.models import AgentMessage, LlmCall  # noqa: E402
from app.modules.agent import capabilities  # noqa: E402,F401
from app.modules.agent.evaluation.check import score  # noqa: E402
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


def _load(args) -> list[dict]:
    """Old questions.yaml items, or generated / real cases from --files, filtered."""
    if not args.files:
        return yaml.safe_load(QUESTIONS.read_text(encoding="utf-8"))[: args.limit]
    items: list[dict] = []
    for name in args.files:
        cases = yaml.safe_load(Path(name).read_text(encoding="utf-8")) or []
        per_type: dict[str, int] = {}
        for case in cases:
            kind = case.get("type", "question")
            if args.types and kind not in args.types:
                continue
            if args.per_type and per_type.get(kind, 0) >= args.per_type:
                continue
            per_type[kind] = per_type.get(kind, 0) + 1
            items.append(case)
    return items[: args.limit]


def _score(item: dict, reply, tools: set[str]) -> list[str]:
    if "expect_values" in item:  # a generated or real case (agent/evaluation)
        return score(item, reply.text)[1]
    return check(item, reply, tools)


def _report(results: list[dict]) -> None:
    table: dict[tuple, list[int]] = {}
    for r in results:
        key = (r["survey_id"], r["type"])
        table.setdefault(key, [0, 0])
        table[key][0] += r["passed"]
        table[key][1] += 1
    print("\nPass rate by survey and question type:")
    for (survey_id, kind), (ok, total) in sorted(table.items(), key=lambda kv: (str(kv[0][0]), kv[0][1])):
        print(f"  survey {survey_id:<6} {kind:<15} {ok:>3}/{total:<3} {100 * ok / total:5.1f}%")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--survey", type=int, help="for questions.yaml items without a survey_id")
    parser.add_argument("--files", nargs="*", help="generated / real case files (default: questions.yaml)")
    parser.add_argument("--types", nargs="*", help="only these question types")
    parser.add_argument("--per-type", type=int, help="at most this many questions per type per file")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--out", help="save every result here (JSON), to compare runs")
    parser.add_argument("--dry-run", action="store_true", help="list the questions; no model call")
    args = parser.parse_args()
    items = _load(args)
    if args.dry_run:
        for n, item in enumerate(items, 1):
            print(f"[{n:3}] survey {item.get('survey_id') or args.survey} {item.get('type', 'question'):<15} "
                  f"{item['question']}")
        print(f"\n{len(items)} question(s); nothing was asked.")
        return 0
    if not args.files and args.survey is None:
        parser.error("--survey is required with questions.yaml")
    started = time.time()
    db = SessionLocal()
    results: list[dict] = []
    try:
        for n, item in enumerate(items, 1):
            survey_id = item.get("survey_id") or args.survey
            scope = AgentScope(partner_id=None,  # Nimbli; partners not exposed for now
                               user_id="agent-eval", survey_id=survey_id)
            try:
                reply = handle_message(db, scope, item["question"])
            except Exception as exc:  # noqa: BLE001
                print(f"[{n:3}] ERROR {item['question']}\n      {exc}")
                results.append({"id": item.get("id"), "survey_id": survey_id, "type": item.get("type", "question"),
                                "question": item["question"], "passed": False, "problems": [str(exc)]})
                continue
            tools = {m.tool_name for m in db.query(AgentMessage)
                     .filter(AgentMessage.conversation_id == reply.conversation_id,
                             AgentMessage.role == "tool")}
            problems = _score(item, reply, tools)
            results.append({"id": item.get("id"), "survey_id": survey_id, "type": item.get("type", "question"),
                            "question": item["question"], "passed": not problems, "problems": problems,
                            "answer": reply.text, "method": reply.method, "tools": sorted(tools),
                            "expected": item.get("expect_values"), "expected_places": item.get("expect_places")})
            print(f"[{n:3}] {'PASS' if not problems else 'FAIL'} {item['question']}")
            for problem in problems:
                print(f"      - {problem}")
            if problems and reply.method:
                print(f"      how: {reply.method[-1]['explain']}")
            print(f"      > {reply.text[:200]!r}")
        calls = db.query(LlmCall).filter(LlmCall.created_at >= _since(started)).all()
    finally:
        db.close()
    tokens_in = sum(c.input_tokens for c in calls)
    tokens_out = sum(c.output_tokens for c in calls)
    cost = tokens_in / 1e6 * PRICE_IN + tokens_out / 1e6 * PRICE_OUT
    passed = sum(r["passed"] for r in results)
    _report(results)
    print(f"\n{passed}/{len(items)} passed; {len(calls)} model calls, {tokens_in:,} in / "
          f"{tokens_out:,} out tokens ≈ ${cost:.4f}")
    if args.out:
        Path(args.out).write_text(json.dumps({"passed": passed, "total": len(items), "cost_usd": round(cost, 4),
                                              "tokens_in": tokens_in, "tokens_out": tokens_out,
                                              "results": results}, indent=1, default=str), encoding="utf-8")
        print(f"Saved to {args.out}")
    return 0 if passed == len(items) else 1


def _since(epoch: float):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(epoch, tz=timezone.utc)


if __name__ == "__main__":
    raise SystemExit(main())
