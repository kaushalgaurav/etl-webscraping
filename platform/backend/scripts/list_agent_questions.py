"""List questions people asked Nima, with its answers and methods, to pick test cases from.

    venv/bin/python scripts/list_agent_questions.py --survey 101 [--since 2026-12-01] [--limit 50]

Read-only. Copy good questions into tests/agent_eval/real_questions.yaml with the expected
answer (same fields as the generated cases), then run them with scripts/run_agent_eval.py.
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.db.session import SessionLocal  # noqa: E402
from app.models import AgentConversation, AgentMessage  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--survey", type=int, required=True)
    parser.add_argument("--since", help="YYYY-MM-DD")
    parser.add_argument("--limit", type=int, default=50)
    args = parser.parse_args()
    db = SessionLocal()
    try:
        q = (db.query(AgentMessage, AgentConversation.user_id)
             .join(AgentConversation, AgentConversation.id == AgentMessage.conversation_id)
             .filter(AgentConversation.survey_id == args.survey, AgentMessage.role == "user",
                     AgentConversation.user_id != "agent-eval"))
        if args.since:
            q = q.filter(AgentMessage.created_at >= datetime.fromisoformat(args.since).replace(tzinfo=timezone.utc))
        for question, user in q.order_by(AgentMessage.created_at.desc()).limit(args.limit):
            later = (db.query(AgentMessage).filter(AgentMessage.conversation_id == question.conversation_id,
                                                   AgentMessage.created_at >= question.created_at)
                     .order_by(AgentMessage.created_at, AgentMessage.id).all())
            answer, methods = "", []
            for m in later[1:]:
                if m.role == "user":
                    break
                if m.role == "tool" and m.tool_name == "run_query":
                    try:
                        methods.append(json.loads(m.content).get("method", {}).get("explain"))
                    except ValueError:
                        pass
                if m.role == "assistant" and not m.tool_calls and m.content:
                    answer = m.content
            print(f"{question.created_at:%Y-%m-%d %H:%M} ({user}) Q: {question.content}")
            print(f"    A: {answer[:300]!r}")
            for method in filter(None, methods):
                print(f"    how: {method}")
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
