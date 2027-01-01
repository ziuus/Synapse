"""Offline launcher mocks and a harmless in-process ASGI browser boundary fixture."""

import ast
import asyncio
import contextlib
import io
from pathlib import Path
import runpy
import sys
import types
import unittest
from unittest.mock import Mock, patch

from interfaces import local_access

ROOT = Path(__file__).resolve().parents[1]


class LaunchDefaults(unittest.TestCase):
    def setUp(self):
        self.run = Mock()
        self.demo = Mock()
        self.ui = Mock(return_value=self.demo)
        self.logger = Mock()
        self.modules = {
            "uvicorn": types.SimpleNamespace(run=self.run),
            "interfaces.webui": types.SimpleNamespace(build_ui=self.ui),
            "core.logger": types.SimpleNamespace(get_logger=Mock(return_value=self.logger)),
        }
        self.patch_modules = patch.dict(sys.modules, self.modules)
        self.patch_modules.start()
        self.addCleanup(self.patch_modules.stop)

    def main(self, mode):
        with patch.object(sys, "argv", [str(ROOT / "main.py"), mode]), contextlib.redirect_stdout(io.StringIO()) as stdout:
            with self.assertRaises(SystemExit) as stopped:
                runpy.run_path(str(ROOT / "main.py"), run_name="__main__")
        self.assertIsNone(stopped.exception.code)
        return stdout.getvalue()

    def test_unified_launcher(self):
        self.assertIn("http://127.0.0.1:8000", self.main("--serve"))
        self.run.assert_called_once_with("interfaces.api:app", host="127.0.0.1", port=8000, reload=False)
        self.ui.assert_not_called()

    def test_api_launcher(self):
        self.assertIn("http://127.0.0.1:8000", self.main("--api"))
        self.run.assert_called_once_with("interfaces.api:app", host="127.0.0.1", port=8000, reload=True)
        self.ui.assert_not_called()

    def test_legacy_web_launcher(self):
        self.assertIn("http://127.0.0.1:7860", self.main("--web"))
        self.ui.assert_called_once_with()
        self.demo.queue.assert_called_once_with()
        self.demo.launch.assert_called_once_with(server_name="127.0.0.1", server_port=7860, share=False)
        self.run.assert_not_called()

    def direct_guard(self, relative, namespace):
        # Execute only the real __main__ guard, not provider/desktop/API imports.
        source = (ROOT / relative).read_text(encoding="utf-8")
        tree = ast.parse(source)
        guards = [node for node in tree.body if isinstance(node, ast.If)
                  and ast.unparse(node.test) == "__name__ == '__main__'"]
        self.assertEqual(len(guards), 1)
        namespace["__name__"] = "__main__"
        exec(compile(ast.Module(body=guards[0].body, type_ignores=[]), relative, "exec"), namespace)

    def test_direct_api_guard(self):
        self.direct_guard("interfaces/api.py", {"run_api": local_access.run_api})
        self.run.assert_called_once_with("interfaces.api:app", host="127.0.0.1", port=8000, reload=True)

    def test_direct_legacy_web_guard(self):
        self.direct_guard("interfaces/webui.py", {"build_ui": self.ui})
        self.ui.assert_called_once_with()
        self.demo.queue.assert_called_once_with()
        self.demo.launch.assert_called_once_with(server_name="127.0.0.1", server_port=7860, share=False)

    def test_actual_api_source_installs_boundary_and_only_local_launches(self):
        api = ast.parse((ROOT / "interfaces/api.py").read_text(encoding="utf-8"))
        installs = [node for node in api.body if isinstance(node, ast.Expr)
                    and isinstance(node.value, ast.Call)
                    and ast.unparse(node.value) == "install_local_access(app)"]
        self.assertEqual(len(installs), 1)
        for name in ("main.py", "interfaces/api.py", "interfaces/webui.py"):
            self.assertNotIn("0.0.0.0", (ROOT / name).read_text(encoding="utf-8"))


class BrowserBoundary(unittest.TestCase):
    def setUp(self):
        from starlette.applications import Starlette
        from starlette.responses import PlainTextResponse
        from starlette.routing import Route
        self.calls = []
        async def fictional(request):
            self.calls.append(request.method)
            return PlainTextResponse("fictional only")
        self.app = Starlette(routes=[Route("/fixture", fictional, methods=["GET", "POST"])])
        local_access.install_local_access(self.app)

    def request(self, headers, method="GET"):
        # In-memory ASGI events only. No HTTP client, sockets, DNS or real API routes.
        events = []
        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}
        async def send(event):
            events.append(event)
        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
                 "method": method, "scheme": "http", "path": "/fixture", "raw_path": b"/fixture",
                 "root_path": "", "query_string": b"", "headers": headers,
                 "server": ("127.0.0.1", 8000), "client": ("127.0.0.1", 8888)}
        asyncio.run(self.app(scope, receive, send))
        start = events[0]
        return start["status"], dict(start["headers"])

    def test_loopback_host_and_local_nonbrowser_requests(self):
        for host in (b"localhost:8000", b"127.0.0.1:8000"):
            status, headers = self.request([(b"host", host)])
            self.assertEqual(status, 200)
            self.assertNotIn(b"access-control-allow-origin", headers)
        self.assertEqual(self.calls, ["GET", "GET"])

    def test_local_browser_dev_preflight_and_request(self):
        for origin in local_access.LOCAL_ORIGINS:
            with self.subTest(origin=origin):
                headers = [(b"host", b"127.0.0.1:8000"), (b"origin", origin.encode())]
                status, response = self.request(headers + [
                    (b"access-control-request-method", b"POST"),
                    (b"access-control-request-headers", b"content-type"),
                ], "OPTIONS")
                self.assertEqual(status, 200)
                self.assertEqual(response[b"access-control-allow-origin"], origin.encode())
                self.assertNotIn(b"access-control-allow-credentials", response)
                status, response = self.request(headers, "POST")
                self.assertEqual(status, 200)
                self.assertEqual(response[b"access-control-allow-origin"], origin.encode())
        self.assertEqual(self.calls, ["POST"] * len(local_access.LOCAL_ORIGINS))

    def test_unexpected_host_and_origin_stop_before_fixture(self):
        cases = [
            ([(b"host", b"other.invalid")], 400),
            ([], 400),
            ([(b"host", b"localhost:8000"), (b"host", b"localhost:8000")], 400),
            ([(b"host", b"localhost:8000"), (b"origin", b"https://other.invalid")], 403),
            ([(b"host", b"localhost:8000"), (b"origin", b"null")], 403),
            ([(b"host", b"localhost:8000"), (b"origin", b"http://localhost:3001")], 403),
            ([(b"host", b"localhost:8000"), (b"origin", b"http://localhost:3000"),
              (b"origin", b"http://localhost:3000")], 403),
            ([(b"host", b"localhost:8000"), (b"sec-fetch-site", b"cross-site")], 403),
        ]
        for headers, expected in cases:
            with self.subTest(headers=headers):
                status, response = self.request(headers, "POST")
                self.assertEqual(status, expected)
                self.assertNotIn(b"access-control-allow-origin", response)
        self.assertEqual(self.calls, [])

    def test_unexpected_preflight_stops_before_cors(self):
        status, response = self.request([
            (b"host", b"127.0.0.1:8000"), (b"origin", b"https://other.invalid"),
            (b"access-control-request-method", b"POST"),
        ], "OPTIONS")
        self.assertEqual(status, 403)
        self.assertNotIn(b"access-control-allow-origin", response)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
