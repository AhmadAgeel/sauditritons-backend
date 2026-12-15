"""Offline regression tests for the Saqr integration and unlimited invites."""
import ast
import json
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class IntegrationTests(unittest.TestCase):
    def test_sources_compile(self):
        for name in ("app/chatbot/agent.py", "app/chatbot/schemas.py",
                     "app/routers/chatbot.py", "app/routers/whatsapp.py"):
            ast.parse((ROOT / name).read_text(), filename=name)

    def test_knowledge_is_packaged(self):
        folder = ROOT / "app/chatbot"
        self.assertTrue((folder / "prompt.md").read_text().strip())
        passages = json.loads((folder / "storage/info.json").read_text())
        self.assertTrue(passages)
        self.assertTrue(all(p.get("text") and p.get("section") for p in passages))

    def test_whatsapp_creation_does_not_count_invites(self):
        module = ast.parse((ROOT / "app/routers/whatsapp.py").read_text())
        create = next(n for n in module.body if isinstance(n, ast.FunctionDef)
                      and n.name == "create_ticket")
        self.assertFalse(any(isinstance(n, ast.If) for n in ast.walk(create)))
        self.assertIn("current_user", ast.unparse(create))

    def test_chatbot_router_registered(self):
        self.assertIn("router.include_router(chatbot.router)",
                      (ROOT / "app/routers/__init__.py").read_text())


if __name__ == "__main__":
    unittest.main()
