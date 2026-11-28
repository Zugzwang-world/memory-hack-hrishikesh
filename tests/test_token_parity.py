"""The token estimators must agree.

engine.world keeps a private 6-line estimator (written in parallel with engine.llm) and
engine.llm.estimate_tokens is the gateway estimate. They must give the same number for the
same text, and both must equal the harness's approx_tokens, or the engine would plan its
budgets with one rule and be refused by another.

  python3 -m unittest tests.test_token_parity
"""
from __future__ import annotations

import json
import unittest

from engine import llm, world
from harness.common import approx_tokens

TOOLS_FIXTURE = [
    {"type": "function", "function": {
        "name": "calendar_create_event",
        "description": "Create an event. Titles may be in any script: बैठक, 会议, réunion, 🎉.",
        "parameters": {"type": "object", "properties": {
            "title": {"type": "string"},
            "start": {"type": "string", "description": "ISO time, e.g. 2026-11-03T19:30:00+05:30"},
            "attendees": {"type": "array", "items": {"type": "string"}}},
            "required": ["title", "start"]}}},
    {"type": "function", "function": {
        "name": "contacts_lookup", "description": "Look up a person by name.",
        "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}},
]

TEXT_FIXTURES = {
    "ascii": "Dinner with Kavya and Rohan on Saturday 7 November at 8 pm. Remember the peanut allergy.",
    "ascii_short": "ok",
    "devanagari": "मेरा लॉकर नंबर 214 है और शनिवार को जयपुर में सगाई है",
    "emoji": "🎉🎉🎉 party at 7 🍰🍰",
    "mixed": "Priya की engagement 14 Nov को है 🎊 in Jaipur, café रात 8 बजे",
    "diacritics": "Zoë Müller met José at the café near Škoda in São Paulo",
    "empty": "",
    "one_char": "a",
    "three_ascii": "abc",
    "tool_schema_json": json.dumps(TOOLS_FIXTURE, ensure_ascii=False),
    "tool_schema_json_escaped": json.dumps(TOOLS_FIXTURE, ensure_ascii=True),
}


class TokenParity(unittest.TestCase):
    def test_world_estimator_matches_harness_and_llm(self) -> None:
        for name, text in TEXT_FIXTURES.items():
            with self.subTest(fixture=name):
                expected = approx_tokens(text)
                self.assertEqual(world._tokens(text), expected, "engine.world._tokens vs harness approx_tokens")
                self.assertEqual(llm.approx_tokens(text), expected, "engine.llm.approx_tokens vs harness")
                self.assertEqual(llm.estimate_tokens(text), world._tokens(text),
                                 "engine.llm.estimate_tokens(text) vs engine.world._tokens")

    def test_tool_schema_estimate(self) -> None:
        """A tools list is counted as json.dumps(tools, ensure_ascii=False), as the gateway does."""
        text = json.dumps(TOOLS_FIXTURE, ensure_ascii=False)
        self.assertEqual(llm.estimate_tokens(tools=TOOLS_FIXTURE), world._tokens(text))
        self.assertEqual(llm.estimate_tokens(tools=TOOLS_FIXTURE), approx_tokens(text))

    def test_escaped_schema_is_not_what_the_gateway_counts(self) -> None:
        """ensure_ascii=True would inflate non-ASCII text 6x; the estimator must not use it."""
        loose = world._tokens(json.dumps(TOOLS_FIXTURE, ensure_ascii=False))
        escaped = world._tokens(json.dumps(TOOLS_FIXTURE, ensure_ascii=True))
        self.assertNotEqual(loose, escaped)
        self.assertEqual(llm.estimate_tokens(tools=TOOLS_FIXTURE), loose)


if __name__ == "__main__":
    unittest.main()
