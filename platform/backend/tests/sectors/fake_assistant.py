"""A stand-in for the assistant: answers every numbered line of a sector prompt by rule, and
remembers what it was asked (so tests can see that rebuilds don't ask again)."""
import json
import re

from app.llm.client import FakeLlm, LlmReply, LlmUnavailable

IHME_CONTAINS = {("Maternal and neonatal disorders", "Maternal disorders")}


class FakeAssistant(FakeLlm):
    def __init__(self, steps=None, directions=None, contains=(), units=None, down=False, ways=None,
                 layout=None, over=None):
        super().__init__([])
        self.steps, self.directions = steps or {}, directions or {}
        self.contains, self.units, self.down = set(contains), units or {}, down
        self.ways = ways              # which (x, y) can affect each other; None = all of them
        self.layout = layout          # {heading: "place" | "period"} or a whole answer; None = nothing to add
        self.over = over or {}        # {word in a name: total | latest | average}
        self.asked: list[str] = []

    def chat(self, messages, **kwargs):
        if self.down:
            raise LlmUnavailable("down")
        text = messages[1]["content"]
        self.asked.append(text)
        rows = [(int(i), [p.strip() for p in rest.split(" | ")])
                for i, rest in re.findall(r"^(\d+) \| (.*)$", text, re.M)]
        if text.startswith("Sheet:"):
            return LlmReply(content=json.dumps(self._layout(text)))
        if text.startswith("Yearly"):
            answers = [{"id": i, "way": self._of(self.over, r[0], "average")} for i, r in rows]
        elif text.startswith("Pairs"):
            answers = [{"id": i, "yes": (r[0], r[1]) in self.contains} for i, r in rows]
        elif text.startswith("Ways"):
            answers = [{"id": i, "yes": self.ways is None or any(a in r[0] and b in r[1] for a, b in self.ways)}
                       for i, r in rows]
        elif text.startswith("Headings"):
            answers = [{"id": i, "unit": self.units.get(r[0], "number")} for i, r in rows]
        else:
            answers = [{"id": i, "step": self._of(self.steps, r[0], "impact"),
                        "direction": self._of(self.directions, r[0], "lower")} for i, r in rows]
        return LlmReply(content=json.dumps({"answers": answers}))

    def _layout(self, text):
        answer = {"title_rows": 0, "heading_rows": 1, "place_column": None, "period_column": None, "one_row_per_person": False}
        if self.layout and "heading_rows" in self.layout:
            return {**answer, **self.layout}
        heads = [h.strip() for h in re.search(r"^row 0: (.*)$", text, re.M)[1].split(" | ")]
        for heading, role in (self.layout or {}).items():
            if heading in heads:
                answer[f"{role}_column"] = heads.index(heading)
        return answer

    @staticmethod
    def _of(table, name, default):
        return next((v for k, v in table.items() if k.lower() in name.lower()), default)
