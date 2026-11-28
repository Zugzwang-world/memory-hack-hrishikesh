"""Tests for engine/world.py and engine/world_tools.py against a real local mock world.

The world is a `python -m world.server` subprocess on the first free port in 8150-8159
(persona_a, 2026-11-03), shared by the whole module. Every test that changes state uses its
own tenant name (/t/<name>), which the server loads as a fresh world.

Run:  python3 -m unittest discover -s tests -t . -p "test_world*.py"
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import unittest
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from engine import world_tools
from engine.world import ToolResult, WorldClient, WriteBlocked

ROOT = Path(__file__).resolve().parent.parent
PORT_RANGE = range(8150, 8160)  # lane L5 only

_proc = None
_world_port = None
_stub = None
_stub_port = None
_dead_port = None


def _port_is_free(port):
    s = socket.socket()
    try:
        s.bind(("127.0.0.1", port))
        return True
    except OSError:
        return False
    finally:
        s.close()


def _free_ports(n):
    found = [p for p in PORT_RANGE if _port_is_free(p)]
    if len(found) < n:
        raise RuntimeError(f"need {n} free ports in 8150-8159, found {found}")
    return found[:n]


# ---------------------------------------------------------------- stub server
class _Stub(BaseHTTPRequestHandler):
    """Misbehaving tool server for the transport tests."""
    protocol_version = "HTTP/1.1"
    gets = 0

    def log_message(self, *a):
        pass

    def _reply(self, code, body, ctype="application/json", extra=None):
        data = body.encode() if isinstance(body, str) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        type(self).gets += 1
        self._reply(200, {"tools": [{"type": "function", "function": {"name": "x"}}], "clock": "t"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        self.rfile.read(n)
        name = self.path.rsplit("/", 1)[-1]
        if name in ("slack_send_message", "slack_read_messages"):
            time.sleep(1.5)
            return self._reply(200, {"result": 1})
        if name == "html500":
            return self._reply(500, "<html>boom</html>", "text/html")
        if name == "redir":
            return self._reply(302, "", "text/plain", {"Location": "/elsewhere"})
        if name == "garbled":
            return self._reply(200, "not json at all", "text/plain")
        if name == "err200":
            return self._reply(200, {"error": "soft failure"})
        if name == "echo":
            return self._reply(200, {"result": {"path": self.path}})
        self._reply(404, {"error": "not found"})


def setUpModule():
    global _proc, _world_port, _stub, _stub_port, _dead_port
    _world_port, _stub_port, _dead_port = _free_ports(3)
    env = dict(os.environ)
    env.pop("WORLD_ADMIN_TOKEN", None)
    _proc = subprocess.Popen(
        [sys.executable, "-m", "world.server", "--host", "127.0.0.1", "--port", str(_world_port),
         "--persona", "data/dev/persona_a", "--date", "2026-11-03"],
        cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    deadline = time.time() + 15
    while time.time() < deadline:
        if _proc.poll() is not None:
            raise RuntimeError("world.server exited early")
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{_world_port}/health", timeout=1).read()
            break
        except OSError:
            time.sleep(0.1)
    else:
        raise RuntimeError("world.server did not start")
    _stub = ThreadingHTTPServer(("127.0.0.1", _stub_port), _Stub)
    _stub.daemon_threads = True
    threading.Thread(target=_stub.serve_forever, daemon=True).start()


def tearDownModule():
    if _stub is not None:
        _stub.shutdown()
        _stub.server_close()
    if _proc is not None:
        _proc.terminate()
        try:
            _proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            _proc.kill()
            _proc.wait(timeout=5)


# -------------------------------------------------------------------- helpers
def _base(tenant=None):
    return f"http://127.0.0.1:{_world_port}/t/{tenant or 'l5-' + uuid.uuid4().hex[:8]}"


def _admin(base, path, body=None):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(f"{base}/admin/{path}", data=data, method="POST" if data else "GET",
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())


def _client(base, **kw):
    return WorldClient(f"{base}/tools", mcp_url=f"{base}/mcp", **kw)


def _audit_len(base):
    return len(_admin(base, "audit?since=0")["audit"])


def _names(tools):
    return [t["function"]["name"] for t in tools]


# ---------------------------------------------------------------------- table
class TestToolTable(unittest.TestCase):
    def test_table_names_match_live_world(self):
        live = _names(_client(_base()).schemas())
        table = list(world_tools.TOOL_TABLE)
        self.assertEqual(sorted(live), sorted(table),
                         f"only in live world: {sorted(set(live) - set(table))}; "
                         f"only in table: {sorted(set(table) - set(live))}")
        self.assertEqual(live, table, "table order differs from the world's tool order")
        self.assertEqual(len(table), 29)

    def test_table_kinds_and_apps_match_world_state(self):
        from world import state
        for name, spec in state.TOOLS.items():
            row = world_tools.TOOL_TABLE.get(name)
            self.assertIsNotNone(row, f"{name} missing from table")
            self.assertEqual(row.kind, spec["kind"], name)
            self.assertEqual(row.app, name.split("_", 1)[0], name)
        self.assertEqual(set(world_tools.APPS), set(state.APPS))
        self.assertEqual(len(world_tools.READ_TOOLS), 17)
        self.assertEqual(len(world_tools.WRITE_TOOLS), 12)

    def test_audience_rules(self):
        for name, row in world_tools.TOOL_TABLE.items():
            if row.kind == world_tools.READ:
                self.assertEqual(row.audience, world_tools.NONE, name)
            else:
                self.assertIn(row.audience, (world_tools.INTERNAL, world_tools.OTHERS), name)
        for name in ("slack_send_message", "slack_schedule_message", "calendar_create_event",
                     "calendar_update_event", "calendar_cancel_event", "calendar_respond",
                     "email_send", "email_reply", "docs_comment"):
            self.assertTrue(world_tools.visible_to_others(name), name)
        for name in ("reminders_create", "reminders_complete"):
            self.assertFalse(world_tools.visible_to_others(name), name)
        self.assertFalse(world_tools.visible_to_others("tasks_update", {"status": "done"}))
        self.assertTrue(world_tools.visible_to_others("tasks_update", {"comment": "ping"}))
        self.assertFalse(world_tools.visible_to_others("tasks_update", {"comment": ""}))

    def test_unknown_names_fail_closed(self):
        self.assertTrue(world_tools.is_write("no_such_tool"))
        self.assertTrue(world_tools.visible_to_others("no_such_tool"))
        self.assertFalse(world_tools.is_known("no_such_tool"))
        self.assertFalse(world_tools.is_write("slack_read_messages"))

    def test_tools_for_apps(self):
        self.assertEqual(len(world_tools.tools_for_apps(None)), 29)
        self.assertEqual(len(world_tools.tools_for_apps("slack")), 6)
        self.assertEqual(len(world_tools.tools_for_apps(["Slack", " calendar "])), 13)
        self.assertEqual(world_tools.tools_for_apps("nonsense"), ())


# -------------------------------------------------------------------- schemas
class TestSchemas(unittest.TestCase):
    def test_all_29_schemas(self):
        tools = _client(_base()).schemas()
        self.assertEqual(len(tools), 29)
        for t in tools:
            self.assertEqual(t["type"], "function")
            self.assertIn("parameters", t["function"])

    def test_apps_returns_strict_subset(self):
        c = _client(_base())
        everything = set(_names(c.schemas()))
        for apps, count in (("slack", 6), ("calendar", 7), ("slack,calendar", 13), ("email,tasks", 9),
                            ("contacts", 1), (["docs", "reminders"], 6)):
            got = _names(c.schemas(apps))
            self.assertEqual(len(got), count, apps)
            self.assertTrue(set(got) < everything, apps)  # strict subset
            self.assertEqual(set(got), set(world_tools.tools_for_apps(apps)), apps)

    def test_unknown_app_and_empty_selection(self):
        self.assertEqual(_client(_base()).schemas("nonsense"), [])
        before = _Stub.gets
        c = WorldClient(f"http://127.0.0.1:{_stub_port}/tools")
        self.assertEqual(c.schemas([]), [])
        self.assertEqual(c.schemas(""), [])
        self.assertEqual(c.schemas(" , "), [])
        self.assertEqual(c.schemas_result([]).data, [])
        self.assertEqual(_Stub.gets, before)  # no HTTP for an empty selection

    def test_token_estimates_match_gateway_rule(self):
        c = _client(_base())
        expected = {None: 2368, "slack": 499, "calendar": 640, "slack,calendar": 1139,
                    "email,tasks": 750, "contacts": 63}
        for apps, tokens in expected.items():
            self.assertEqual(c.schema_tokens(apps), tokens, apps)
        try:
            from harness.common import approx_tokens
        except ImportError:  # pragma: no cover
            self.skipTest("harness.common not importable")
        for apps in expected:
            self.assertEqual(c.schema_tokens(apps),
                             approx_tokens(json.dumps(c.schemas(apps), ensure_ascii=False)), apps)

    def test_schemas_are_cached_per_selection(self):
        before = _Stub.gets
        c = WorldClient(f"http://127.0.0.1:{_stub_port}/tools")
        c.schemas()
        c.schemas()
        c.schema_tokens()
        self.assertEqual(_Stub.gets - before, 1)
        c.schemas("slack")
        c.schemas(["slack"])
        self.assertEqual(_Stub.gets - before, 2)
        first = c.schemas()
        first.append("mutated")
        self.assertNotIn("mutated", c.schemas())

    def test_schema_failure_returns_empty_list_and_reason(self):
        c = WorldClient(f"http://127.0.0.1:{_dead_port}/tools")
        self.assertEqual(c.schemas(), [])
        res = c.schemas_result()
        self.assertFalse(res.ok)
        self.assertIn("could not reach", res.error)


# ---------------------------------------------------------------------- calls
class TestCalls(unittest.TestCase):
    def test_one_read(self):
        base = _base()
        c = _client(base)
        res = c.call("contacts_lookup", {"query": "nikhil"})
        self.assertIsInstance(res, ToolResult)
        self.assertTrue(res.ok, res.error)
        self.assertEqual(res.status, 200)
        self.assertIsNone(res.error)
        self.assertGreaterEqual(res.ms, 0)
        self.assertEqual(res.data[0]["slack"], "@nikhil")
        self.assertEqual(c.call_count, 1)
        self.assertEqual(c.error_count, 0)
        self.assertEqual(len(c.trace), 1)
        entry = c.trace[0]
        self.assertEqual(set(entry), {"tool", "args", "ok", "result_summary"})
        self.assertEqual((entry["tool"], entry["args"], entry["ok"]), ("contacts_lookup", {"query": "nikhil"}, True))
        self.assertIn("nikhil", entry["result_summary"])
        self.assertLessEqual(len(entry["result_summary"]), 200)

    def test_one_write_changes_state(self):
        base = _base()
        other = _base()  # a different tenant: must stay untouched
        c = _client(base)
        before = len(_admin(base, "state")["reminders"])
        res = c.call("reminders_create", {"text": "L5 transport test", "due": "2026-11-04T09:00:00+05:30"})
        self.assertTrue(res.ok, res.error)
        rid = res.data["id"]
        after = _admin(base, "state")["reminders"]
        self.assertEqual(len(after), before + 1)
        self.assertIn(rid, [r["id"] for r in after])
        listed = c.call("reminders_list", {"status": "open"})
        self.assertIn(rid, [r["id"] for r in listed.data])
        self.assertEqual(len(_admin(other, "state")["reminders"]), before)
        audit = _admin(base, "audit?since=0")["audit"]
        self.assertEqual([a["tool"] for a in audit if a["kind"] == "write"], ["reminders_create"])

    def test_tool_error_comes_back_as_result(self):
        c = _client(_base())
        res = c.call("reminders_create", {"text": "too late", "due": "2020-01-01T00:00:00+05:30"})
        self.assertFalse(res.ok)
        self.assertEqual(res.status, 400)
        self.assertIn("future", res.error)
        self.assertIsNone(res.data)
        self.assertEqual(c.error_count, 1)
        self.assertFalse(c.trace[-1]["ok"])
        self.assertIn("future", c.trace[-1]["result_summary"])

    def test_bad_arguments_and_unknown_tool_are_results(self):
        c = _client(_base())
        res = c.call("contacts_lookup", {"nonsense": 1})
        self.assertFalse(res.ok)
        self.assertEqual(res.status, 400)
        self.assertIn("bad arguments", res.error)
        res = c.call("no_such_tool", {})
        self.assertFalse(res.ok)
        self.assertEqual(res.status, 400)
        self.assertIn("unknown tool", res.error)

    def test_call_outside_act_returns_the_worlds_refusal(self):
        base = _base()
        c = _client(base)
        self.assertTrue(c.call("contacts_lookup", {"query": "nikhil"}).ok)
        _admin(base, "lock", {"locked": True})
        res = c.call("contacts_lookup", {"query": "nikhil"})
        self.assertFalse(res.ok)
        self.assertEqual(res.status, 400)
        self.assertIn("only available during /act", res.error)
        reminders = len(_admin(base, "state")["reminders"])
        write = c.call("reminders_create", {"text": "x", "due": "2026-11-04T09:00:00+05:30"})
        self.assertFalse(write.ok)
        self.assertEqual(write.status, 400)
        self.assertEqual(len(_admin(base, "state")["reminders"]), reminders)  # the refused write changed nothing
        _admin(base, "lock", {"locked": False})
        self.assertTrue(c.call("contacts_lookup", {"query": "nikhil"}).ok)

    def test_args_as_json_text_and_none(self):
        c = _client(_base())
        self.assertTrue(c.call("slack_list_channels").ok)
        self.assertTrue(c.call("slack_list_channels", None).ok)
        res = c.call("contacts_lookup", '{"query": "nikhil"}')
        self.assertTrue(res.ok, res.error)
        self.assertEqual(c.trace[-1]["args"], {"query": "nikhil"})

    def test_local_rejections_send_nothing(self):
        base = _base()
        c = _client(base)
        n = _audit_len(base)
        for name, args in (("../admin/lock", {}), ("a b", {}), ("", {}), ("x/y", {}),
                           ("contacts_lookup", "not json"), ("contacts_lookup", [1, 2]),
                           ("contacts_lookup", {"query": object()}), ("contacts_lookup", {"query": float("nan")})):
            res = c.call(name, args)
            self.assertFalse(res.ok, (name, args))
            self.assertEqual(res.status, 0, (name, args))
        self.assertEqual(_audit_len(base), n)
        self.assertEqual(c.call_count, 8)
        self.assertEqual(c.error_count, 8)

    def test_trace_list_is_shared_with_the_caller(self):
        trace = []
        c = _client(_base(), trace=trace)
        c.call("slack_list_channels")
        c.call("contacts_lookup", {"query": "x"})
        self.assertIs(c.trace, trace)
        self.assertEqual([e["tool"] for e in trace], ["slack_list_channels", "contacts_lookup"])

    def test_trace_args_are_a_copy(self):
        c = _client(_base())
        args = {"query": "nikhil"}
        c.call("contacts_lookup", args)
        args["query"] = "changed"
        self.assertEqual(c.trace[0]["args"], {"query": "nikhil"})

    def test_non_ascii_arguments_round_trip(self):
        base = _base()
        c = _client(base)
        text = "reminder — दिवाली"
        res = c.call("reminders_create", {"text": text, "due": "2026-11-04T09:00:00+05:30"})
        self.assertTrue(res.ok, res.error)
        self.assertEqual(res.data["text"], text)

    def test_mcp_url_is_kept_but_unused(self):
        base = _base()
        c = _client(base)
        self.assertTrue(c.mcp_url.endswith("/mcp"))
        self.assertTrue(c.call("slack_list_channels").ok)


# ------------------------------------------------------------------- readonly
class TestReadonly(unittest.TestCase):
    def test_write_blocked_before_any_http(self):
        base = _base()
        c = _client(base, readonly=True)
        n = _audit_len(base)
        with self.assertRaises(WriteBlocked) as ctx:
            c.call("slack_send_message", {"to": "@nikhil", "text": "hello"})
        self.assertEqual(ctx.exception.tool, "slack_send_message")
        self.assertEqual(_audit_len(base), n)
        self.assertEqual(c.blocked_count, 1)
        self.assertEqual(c.call_count, 0)
        self.assertEqual(len(c.trace), 1)
        self.assertEqual(c.trace[0]["tool"], "slack_send_message")
        self.assertFalse(c.trace[0]["ok"])
        self.assertIn("blocked", c.trace[0]["result_summary"])

    def test_reads_pass_in_readonly(self):
        c = _client(_base(), readonly=True)
        res = c.call("contacts_lookup", {"query": "nikhil"})
        self.assertTrue(res.ok, res.error)
        self.assertEqual(c.blocked_count, 0)

    def test_every_write_tool_is_blocked_and_no_read_tool_is(self):
        # The URL is a dead port: a blocked write must raise WriteBlocked, never a connection error.
        c = WorldClient(f"http://127.0.0.1:{_dead_port}/tools", readonly=True)
        for name in sorted(world_tools.WRITE_TOOLS):
            with self.assertRaises(WriteBlocked, msg=name):
                c.call(name, {})
        self.assertEqual(c.blocked_count, 12)
        for name in sorted(world_tools.READ_TOOLS):
            res = c.call(name, {})  # reaches the HTTP layer, which fails: a result, not WriteBlocked
            self.assertFalse(res.ok, name)
            self.assertEqual(res.status, 0, name)

    def test_unknown_tool_is_blocked_in_readonly(self):
        c = WorldClient(f"http://127.0.0.1:{_dead_port}/tools", readonly=True)
        with self.assertRaises(WriteBlocked):
            c.call("brand_new_tool", {})

    def test_readonly_can_be_switched_off(self):
        base = _base()
        c = _client(base, readonly=True)
        with self.assertRaises(WriteBlocked):
            c.call("reminders_create", {"text": "x", "due": "2026-11-04T09:00:00+05:30"})
        c.readonly = False
        self.assertTrue(c.call("reminders_create", {"text": "x", "due": "2026-11-04T09:00:00+05:30"}).ok)


# ------------------------------------------------------------------ transport
class TestTransport(unittest.TestCase):
    def _stub_client(self, **kw):
        return WorldClient(f"http://127.0.0.1:{_stub_port}/tools", **kw)

    def test_timeout_is_a_result(self):
        c = self._stub_client(timeout=0.3)
        t0 = time.time()
        res = c.call("slack_read_messages", {"conversation": "#x"})
        self.assertLess(time.time() - t0, 1.2)
        self.assertFalse(res.ok)
        self.assertEqual(res.status, 0)
        self.assertIn("timed out", res.error)
        self.assertNotIn("may or may not", res.error)  # a read
        res = c.call("slack_send_message", {"to": "@x", "text": "hi"}, timeout=0.3)
        self.assertIn("timed out", res.error)
        self.assertIn("may or may not", res.error)  # a write: outcome unknown

    def test_connection_refused_is_a_result(self):
        c = WorldClient(f"http://127.0.0.1:{_dead_port}/tools")
        res = c.call("slack_send_message", {"to": "@x", "text": "hi"})
        self.assertFalse(res.ok)
        self.assertEqual(res.status, 0)
        self.assertIn("could not reach", res.error)
        self.assertNotIn("may or may not", res.error)  # never reached a server

    def test_non_json_error_body(self):
        res = self._stub_client().call("html500", {})
        self.assertFalse(res.ok)
        self.assertEqual(res.status, 500)
        self.assertIn("HTTP 500", res.error)
        self.assertIn("boom", res.error)

    def test_redirects_are_not_followed(self):
        res = self._stub_client().call("redir", {})
        self.assertFalse(res.ok)
        self.assertEqual(res.status, 302)

    def test_garbled_and_soft_error_bodies(self):
        res = self._stub_client().call("garbled", {})
        self.assertFalse(res.ok)
        self.assertIn("unexpected response", res.error)
        res = self._stub_client().call("err200", {})
        self.assertFalse(res.ok)
        self.assertEqual(res.error, "soft failure")

    def test_tool_name_is_a_single_path_segment(self):
        res = self._stub_client().call("echo", {})
        self.assertTrue(res.ok)
        self.assertEqual(res.data["path"], "/tools/echo")

    def test_only_http_urls(self):
        for url in ("file:///etc/hosts", "ftp://127.0.0.1/tools", "tools", ""):
            c = WorldClient(url)
            res = c.call("slack_list_channels")
            self.assertFalse(res.ok, url)
            self.assertEqual(res.status, 0, url)
            self.assertEqual(c.schemas(), [], url)

    def test_trailing_slash_in_tools_url(self):
        res = WorldClient(f"http://127.0.0.1:{_stub_port}/tools/").call("echo", {})
        self.assertEqual(res.data["path"], "/tools/echo")

    def test_summary_is_clipped(self):
        res = ToolResult(ok=True, data=["x" * 500])
        self.assertLessEqual(len(res.summary()), 200)
        self.assertTrue(res.summary().endswith("..."))
        self.assertLessEqual(len(res.summary(50)), 50)

    def test_counters(self):
        c = self._stub_client()
        c.call("echo", {})
        c.call("html500", {})
        c.call("not a name", {})
        self.assertEqual((c.call_count, c.error_count, c.blocked_count), (3, 2, 0))
        self.assertGreater(c.total_ms, 0)


if __name__ == "__main__":
    unittest.main()
