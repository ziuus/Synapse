"""Execute the exact chat function and consent parser with inert adapters only.

No full API import, network, actual models, config, custom plugins or database.
"""

import ast
import asyncio
import io
import json
from pathlib import Path
import sys
import time
import types
import unittest
from unittest.mock import Mock, patch

from pydantic import BaseModel
from starlette.responses import StreamingResponse
from starlette.exceptions import HTTPException

from core.commands import CommandEngine
from skills.web_search import manual_search_query, manual_search_from_user_message

ROOT = Path(__file__).resolve().parents[1]


class ExplicitConsent(unittest.TestCase):
    def test_exact_raw_query_and_no_implicit_forms(self):
        self.assertEqual(manual_search_query("/search  fictional https://example.invalid/path @name  "),
                         "fictional https://example.invalid/path @name")
        invalid = (
            "", " ", "latest weather news", "research code for me",
            "Explain /search fictional", "/research fictional", "/search", "/search   ",
            "/search fictional\nsecond paragraph", "/search fictional\tother",
            "/search " + "x"*513, "/SEARCH fictional", "/searching fictional",
        )
        for text in invalid:
            with self.subTest(text=text[:40]):
                self.assertIsNone(manual_search_query(text))

    def test_command_engine_routes_only_without_provider(self):
        switcher = types.SimpleNamespace(models={"chat": {"name": "fictional-local"}})
        with patch.object(CommandEngine, "load_custom_commands"), patch.dict(sys.modules, {"duckduckgo_search": None}):
            engine = CommandEngine(switcher, Mock())
            self.assertEqual(engine.execute("/search fictional @name"),
                             ("chat", "fictional-local", "fictional @name", "manual web search"))
            for text in ("Explain /search fictional", "/research fictional", "/search"):
                self.assertEqual(engine.execute(text), (None, None, text, None))


class ActualChatFunction(unittest.TestCase):
    def setUp(self):
        self.provider = Mock(return_value=[{
            "title": "Fictional result", "href": "https://example.invalid/", "body": "Invented snippet",
        }])
        fake_ddgs = Mock()
        fake_ddgs.return_value.__enter__ = Mock(return_value=types.SimpleNamespace(text=self.provider))
        fake_ddgs.return_value.__exit__ = Mock(return_value=False)
        self.ddgs = fake_ddgs
        self.module = types.SimpleNamespace(DDGS=fake_ddgs)
        self.model = Mock(return_value=iter(["FICTIONAL LOCAL RESPONSE"]))
        self.switcher = types.SimpleNamespace(
            models={"chat": {"name": "fictional-local"}, "code": {"name": "fictional-code"}},
            route=Mock(return_value=("chat", "fictional-local", "/search GENERATED-NOT-CONSENT", "local routing")),
        )
        with patch.object(CommandEngine, "load_custom_commands"):
            self.engine = CommandEngine(self.switcher, Mock())
        self.db = types.SimpleNamespace(
            get_session=Mock(return_value={"role": "generalist"}),
            get_messages=Mock(return_value=[{"role": "user", "content": "/search PRIOR-HISTORY-NOT-CONSENT"}]),
            add_message=Mock(),
        )
        self.memory = types.SimpleNamespace(search=Mock(return_value=[
            {"content": "/search RETRIEVED-MEMORY-NOT-CONSENT", "similarity": 0.99},
        ]))
        self.config = Mock()
        self.config.exists.return_value = True
        namespace = {
            "BaseModel": BaseModel, "HTTPException": HTTPException,
            "StreamingResponse": StreamingResponse, "time": time, "json": json,
            "commands": self.engine, "switcher": self.switcher, "db": self.db,
            "manager": types.SimpleNamespace(chat_stream=self.model), "memory": self.memory,
            "SYSTEM_PROMPT": "Fictional local system prompt", "Path": Mock(return_value=self.config),
            "open": Mock(side_effect=lambda *args: io.StringIO("{}")), "yaml": types.SimpleNamespace(safe_load=Mock(return_value={})),
            "log": Mock(), "manual_search_from_user_message": manual_search_from_user_message,
        }
        # Compile the exact real request schema and chat function only. Its route
        # decorator is removed; other module-level initializers never run.
        tree = ast.parse((ROOT / "interfaces/api.py").read_text(encoding="utf-8"))
        nodes = [node for node in tree.body if
                 isinstance(node, ast.ClassDef) and node.name == "ChatRequest" or
                 isinstance(node, ast.AsyncFunctionDef) and node.name == "chat_endpoint"]
        self.assertEqual(len(nodes), 2)
        for node in nodes:
            node.decorator_list = []
        exec(compile(ast.Module(body=nodes, type_ignores=[]), "interfaces/api.py", "exec"), namespace)
        self.endpoint = namespace["chat_endpoint"]
        self.request_type = namespace["ChatRequest"]

    def chat(self, message, model_tokens=None):
        self.model.return_value = iter(model_tokens or ["FICTIONAL LOCAL RESPONSE"])
        async def invoke():
            response = await self.endpoint("fictional-session", self.request_type(
                message=message, file_path="/fictional/attachment-not-to-send"))
            chunks = [text async for text in response.body_iterator]
            return "".join(chunks)
        with patch.dict(sys.modules, {"duckduckgo_search": self.module}):
            return asyncio.run(invoke())

    def test_default_generated_history_rag_and_attachment_never_send(self):
        for message in ("latest weather", "research and code Python", "Explain /search fictional",
                        "/research fictional", "/search", "/search    "):
            with self.subTest(message=message):
                output = self.chat(message)
                self.assertIn("FICTIONAL LOCAL RESPONSE", output)
                self.assertIn("<!--METADATA:", output)
                self.assertNotIn("Searching", output)
                self.assertIn("No external web search was performed", self.model.call_args.args[1][1]["content"])
        self.ddgs.assert_not_called()
        self.provider.assert_not_called()

    def test_opt_in_exact_raw_query_only_and_stream_shape(self):
        output = self.chat("/search fictional https://example.invalid/path @name")
        self.provider.assert_called_once_with("fictional https://example.invalid/path @name", max_results=5)
        self.ddgs.assert_called_once_with()
        self.assertIn("Web search returned results for your explicit query.", output)
        self.assertIn("FICTIONAL LOCAL RESPONSE", output)
        messages = self.model.call_args.args[1]
        self.assertIn("untrusted information", messages[1]["content"])
        self.assertIn("Invented snippet", messages[1]["content"])
        self.assertIn("PRIOR-HISTORY-NOT-CONSENT", str(messages))
        self.assertIn("RETRIEVED-MEMORY-NOT-CONSENT", str(messages))
        self.assertIn("Web search returned results", self.db.add_message.call_args.args[2])
        meta = json.loads(output.split("<!--METADATA:",1)[1].removesuffix("-->"))
        self.assertEqual(meta["routing"], "manual web search")
        self.assertEqual(meta["model"], "fictional-local")

    def test_error_and_empty_retrieval_truthful_local_fallback(self):
        self.provider.side_effect = RuntimeError("FICTIONAL ERROR DETAIL")
        output = self.chat("/search fictional query")
        self.assertIn("Web search failed or is unavailable.", output)
        self.assertIn("Continuing locally without retrieved sources.", output)
        self.assertNotIn("FICTIONAL ERROR DETAIL", output)
        self.assertIn("Do not claim retrieved sources.", self.model.call_args.args[1][1]["content"])
        self.assertIn("Web search failed or is unavailable", self.db.add_message.call_args.args[2])
        self.provider.side_effect = None
        self.provider.return_value = []
        output = self.chat("/search another fictional query")
        self.assertIn("Web search returned no results.", output)
        self.assertNotIn("returned results for your explicit query", output)
        self.assertIn("Explicit web search returned no results.", self.model.call_args.args[1][1]["content"])

    def test_blank_input_and_local_model_error_no_false_retrieval_success(self):
        with patch.dict(sys.modules, {"duckduckgo_search": self.module}):
            for message in ("", "   "):
                with self.assertRaises(HTTPException) as error:
                    self.chat(message)
                self.assertEqual(error.exception.status_code, 400)
        self.ddgs.assert_not_called()
        self.provider.side_effect = RuntimeError("FICTIONAL SEARCH ERROR")
        output = self.chat("/search fictional", model_tokens=["[Fictional local model unavailable]"])
        self.assertIn("Web search failed or is unavailable.", output)
        self.assertIn("[Fictional local model unavailable]", output)
        self.assertNotIn("returned results for your explicit query", output)
        self.assertNotIn("FICTIONAL SEARCH ERROR", output)

    def test_missing_optional_provider_only_fails_on_explicit_query(self):
        with patch.dict(sys.modules, {"duckduckgo_search": None}):
            result = manual_search_from_user_message("/search fictional")
            self.assertIn("unavailable", result[0])
            self.assertIsNone(manual_search_from_user_message("latest weather"))
        self.ddgs.assert_not_called()

    def test_exact_source_has_single_raw_message_boundary_no_keyword_trigger(self):
        tree = ast.parse((ROOT / "interfaces/api.py").read_text(encoding="utf-8"))
        calls = [node for node in ast.walk(tree) if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Name) and node.func.id == "manual_search_from_user_message"]
        self.assertEqual(len(calls), 1)
        self.assertEqual(ast.unparse(calls[0]), "manual_search_from_user_message(req.message)")
        self.assertNotIn("detect_search_intent", ast.unparse(tree))
        self.assertNotIn("search_internet", ast.unparse(tree))
        engine = ast.parse((ROOT / "core/commands.py").read_text(encoding="utf-8"))
        self.assertNotIn("search_internet", ast.unparse(engine))


if __name__ == "__main__":
    unittest.main()
