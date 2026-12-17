"""Unit tests for backend Word tool schemas, registry, and frontend parity."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from src.backend.prompts.system_prompts import generate_agent_system_prompt
from src.backend.tools import CLIENT_TOOL_CATEGORY, CLIENT_TOOLS, WRITE_WORD_TOOLS, get_tools
from src.backend.tools.word_tools import READ_TOOLS, SELECT_TOOLS, WRITE_TOOLS


def _camel_to_snake(name: str) -> str:
    return re.sub(r"([A-Z])", lambda m: "_" + m.group(1).lower(), name)


class TestWordToolsRegistry(unittest.TestCase):
    def test_tool_counts_and_categories(self) -> None:
        self.assertEqual(len(READ_TOOLS), 11)
        self.assertEqual(len(SELECT_TOOLS), 4)
        self.assertEqual(len(WRITE_TOOLS), 24)
        self.assertEqual(len(CLIENT_TOOLS), 39)
        self.assertEqual(len(CLIENT_TOOL_CATEGORY), 39)
        self.assertEqual(WRITE_WORD_TOOLS, {t.name for t in WRITE_TOOLS})

    def test_all_tools_generate_valid_schemas_and_resolve(self) -> None:
        all_names = list(CLIENT_TOOLS.keys())
        server, client, warnings = get_tools(all_names)
        self.assertEqual(server, [])
        self.assertEqual(warnings, [])
        self.assertEqual(len(client), 39)
        for tool in client:
            schema = tool.args_schema.model_json_schema()
            self.assertEqual(schema["type"], "object")
            self.assertTrue(tool.description.strip(), f"Empty description on {tool.name}")

    def test_frontend_executor_exact_parity(self) -> None:
        ts_path = Path(__file__).resolve().parents[2] / "frontend" / "utils" / "wordTools.ts"
        src = ts_path.read_text(encoding="utf-8")
        # Extract the wordToolExecutors = { ... } block
        start = src.index("export const wordToolExecutors = {")
        end = src.index("export type WordToolName", start)
        block = src[start:end]
        frontend_names = re.findall(r"^\s{2}([a-zA-Z0-9]+):\s*async\b", block, re.MULTILINE)
        frontend_snake = {_camel_to_snake(n) for n in frontend_names}
        backend_names = set(CLIENT_TOOLS.keys())
        self.assertEqual(frontend_snake, backend_names)

    def test_system_prompt_includes_new_tier3_guidance(self) -> None:
        prompt = generate_agent_system_prompt("English", tools=list(CLIENT_TOOLS.values()))
        self.assertIn("`get_document_outline`", prompt)
        self.assertIn("`manage_comment`", prompt)
        self.assertIn("`manage_tracked_changes`", prompt)
        self.assertIn("`edit_table`", prompt)
        self.assertIn("## Structure, Tables & Review", prompt)


if __name__ == "__main__":
    unittest.main()
