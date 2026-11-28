"""Tests for engine/llm.py against a local fake gateway (ports 8140-8149 only).

Run: python3 -m unittest discover -s tests -t .      (about 10 s)
No real model call is made and no .env is read.
"""
from __future__ import annotations

import contextlib
import contextvars
import io
import json
import os
import socket
import threading
import time
import traceback
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest import mock

from engine import llm
from harness import common as hc
from harness import proxy as hp

FAKE_PORT = 8140
HARNESS_PORT = 8141
CLOSED_PORT = 8149

# Built at runtime from parts, never written as one literal.
SENTINEL = "_".join(["sentinel", "key", "7f3a9c21d4e8b6"])

DEVA = "नमस्ते दुनिया, मेरा नाम हृषिकेश है। कल शाम सात बजे जिम।"
EMOJI = "Party time \U0001F389\U0001F389 at 7pm \U0001F973 \U0001F680 done"


# ------------------------------------------------------------------ fake gateway ----
def ok(text="fine", tool_calls=None, finish="stop", usage=None, content=...):
    msg = {"role": "assistant", "content": text if content is ... else content}
    if tool_calls:
        msg["tool_calls"] = tool_calls
    return {"status": 200, "json": {"choices": [{"index": 0, "finish_reason": finish, "message": msg}],
                                    "usage": usage}}


def refuse(status, message="refused", etype="proxy_rejected"):
    return {"status": status, "json": {"error": {"message": "[hackathon proxy] " + message,
                                                 "type": etype, "code": status}}}


class FakeGateway:
    def __init__(self, port):
        self.port = port
        self.lock = threading.Lock()
        self.script = []
        self.requests = []
        gw = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(n)
                body = json.loads(raw or b"{}")
                with gw.lock:
                    gw.requests.append({"path": self.path, "headers": dict(self.headers.items()), "body": body})
                    step = gw.script.pop(0) if gw.script else ok("fine")
                if step.get("delay"):
                    time.sleep(step["delay"])
                if step.get("drop"):
                    self.connection.shutdown(socket.SHUT_RDWR)
                    return
                if step.get("redirect"):
                    self.send_response(302)
                    self.send_header("Location", step["redirect"])
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                payload = step.get("raw")
                if payload is None:
                    j = dict(step["json"])
                    if j.get("usage") is None and "choices" in j:
                        est = hc.approx_tokens(hp.billable_text(body))
                        j["usage"] = {"prompt_tokens": est, "completion_tokens": 3, "total_tokens": est + 3}
                    payload = json.dumps(j, ensure_ascii=False).encode("utf-8")
                self.send_response(step["status"])
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

        self.server = ThreadingHTTPServer(("127.0.0.1", port), H)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def reset(self, *steps):
        with self.lock:
            self.script = list(steps)
            self.requests = []

    def close(self):
        self.server.shutdown()
        self.server.server_close()


GW = None
HARNESS = None
_SAVED = {}


def setUpModule():
    global GW, HARNESS
    _SAVED["cfg"] = dict(hp.CFG)
    GW = FakeGateway(FAKE_PORT)
    hp.CFG.update({"key": "mock", "mock": True, "base": "", "allowed": [llm.ALLOWED_MODEL], "max_input": 8000,
                   "tolerance": 2.0, "max_output": 4096, "reasoning": "none", "timeout": 20, "log": None})
    HARNESS = ThreadingHTTPServer(("127.0.0.1", HARNESS_PORT), hp.Handler)
    HARNESS.daemon_threads = True
    threading.Thread(target=HARNESS.serve_forever, daemon=True).start()


def tearDownModule():
    GW.close()
    HARNESS.shutdown()
    HARNESS.server_close()
    hp.CFG.clear()
    hp.CFG.update(_SAVED.get("cfg", {}))


class Base(unittest.TestCase):
    def setUp(self):
        env = {"OPENAI_BASE_URL": f"http://127.0.0.1:{FAKE_PORT}/v1", "OPENAI_API_KEY": SENTINEL}
        p = mock.patch.dict(os.environ, env)
        p.start()
        self.addCleanup(p.stop)
        for k in ("MODEL", "LLM_LOG", "LLM_LOG_CONTENT"):
            os.environ.pop(k, None)
        for name, val in (("RETRY_BACKOFF_S", 0.01),):
            q = mock.patch.object(llm, name, val)
            q.start()
            self.addCleanup(q.stop)
        GW.reset()

    def user(self, text="hello"):
        return [{"role": "user", "content": text}]

    def sized(self, tokens):
        """One user message whose estimate is exactly `tokens`."""
        return [{"role": "user", "content": "a" * (4 * tokens)}]


# ---------------------------------------------------------------------- estimator ----
class EstimatorTests(unittest.TestCase):
    def test_approx_tokens_equals_harness(self):
        fixtures = ["", "a", "abc", "abcd", "x" * 1001, DEVA, EMOJI, "mix " + DEVA + " end " + EMOJI,
                    "tab\tnewline\n", "\x7f\x80", "\ud800 lone", "é" * 9, "日本語のテキスト and text"]
        for t in fixtures:
            self.assertEqual(llm.approx_tokens(t), hc.approx_tokens(t), repr(t))

    def _requests(self):
        tools = [{"type": "function", "function": {
            "name": "calendar_create_event", "description": "Create an event " + DEVA,
            "parameters": {"type": "object", "properties": {"title": {"type": "string"}}}}}]
        calls = [{"id": "call_1", "type": "function",
                  "function": {"name": "calendar_create_event", "arguments": json.dumps({"title": DEVA + EMOJI})}}]
        return [
            {"messages": [{"role": "system", "content": "You are helpful."},
                          {"role": "user", "content": "What is on today?"}]},
            {"messages": [{"role": "user", "content": DEVA}, {"role": "assistant", "content": EMOJI},
                          {"role": "user", "content": DEVA + " " + EMOJI}]},
            {"messages": [{"role": "user", "content": "book it"},
                          {"role": "assistant", "content": None, "tool_calls": calls},
                          {"role": "tool", "tool_call_id": "call_1", "name": "calendar_create_event",
                           "content": json.dumps({"ok": True, "note": DEVA}, ensure_ascii=False)}],
             "tools": tools, "tool_choice": "auto"},
            {"messages": [{"role": "user", "content": [{"type": "text", "text": DEVA},
                                                       {"type": "text", "text": "plain"}]}],
             "tools": tools, "response_format": {"type": "json_object"}, "stop": ["\n\n", EMOJI],
             "tool_choice": {"type": "function", "function": {"name": "calendar_create_event"}}},
            {"messages": [{"role": "user", "content": ""}, {"role": "assistant", "content": None}]},
        ]

    def test_estimate_equals_gateway_billable_text(self):
        for req in self._requests():
            want = hc.approx_tokens(hp.billable_text(req))
            self.assertEqual(llm.estimate_tokens(req), want)
            self.assertEqual(llm.estimate_tokens(req["messages"], tools=req.get("tools"),
                                                 response_format=req.get("response_format"),
                                                 tool_choice=req.get("tool_choice"), stop=req.get("stop")), want)
            self.assertEqual(llm.billable_text(req["messages"], req.get("tools"), req.get("response_format"),
                                               req.get("stop"), req.get("tool_choice")), hp.billable_text(req))

    def test_estimate_of_a_string(self):
        for t in (DEVA, EMOJI, "plain text here"):
            self.assertEqual(llm.estimate_tokens(t), hc.approx_tokens(t))


# ------------------------------------------------------- parity with the real gateway ----
class HarnessProxyParityTests(Base):
    def setUp(self):
        super().setUp()
        os.environ["OPENAI_BASE_URL"] = f"http://127.0.0.1:{HARNESS_PORT}/v1"
        self.mark(0, 0)

    def mark(self, calls, tokens):
        body = json.dumps({"budget": calls, "token_budget": tokens, "phase": "message", "label": "t"}).encode()
        req = __import__("urllib.request").request.Request(
            f"http://127.0.0.1:{HARNESS_PORT}/calls/mark", data=body, method="POST")
        __import__("urllib.request").request.urlopen(req, timeout=5).read()

    def test_estimate_matches_what_the_real_gateway_counts(self):
        tools = [{"type": "function", "function": {"name": "f", "description": DEVA, "parameters": {"type": "object"}}}]
        msgs = [{"role": "system", "content": "sys " + EMOJI}, {"role": "user", "content": DEVA * 3},
                {"role": "assistant", "content": None, "tool_calls": [
                    {"id": "c1", "type": "function", "function": {"name": "f", "arguments": "{\"a\": \"" + DEVA + "\"}"}}]},
                {"role": "tool", "tool_call_id": "c1", "content": "result " + EMOJI}]
        with llm.request_scope("act"):
            res = llm.chat(msgs, tools=tools, tool_choice="auto", response_format={"type": "text"})
        # The mock gateway reports its own estimate as prompt_tokens.
        self.assertEqual(res.usage["prompt_tokens"], res.est_input_tokens)
        self.assertGreater(res.est_input_tokens, 100)

    def test_gateway_window_429_maps_to_budget_exhausted_and_is_not_charged_locally(self):
        self.mark(1, 0)
        with llm.request_scope("message") as s:
            llm.chat(self.user())
            with self.assertRaises(llm.BudgetExhausted) as cm:
                llm.chat(self.user())
            self.assertEqual(cm.exception.status, 429)
            self.assertEqual(cm.exception.info.get("reason"), "gateway")
            self.assertEqual(s.calls_used, 1)   # the gateway did not charge the refusal, so neither do we

    def test_everything_we_send_passes_the_gateways_own_validation(self):
        with llm.request_scope("act"):
            llm.chat([{"role": "user", "content": "hi", "extra_field": 1}], tools=[{"type": "function", "function": {"name": "f"}}],
                     tool_choice="auto", response_format={"type": "json_object"})
        c = hp.STATE["calls"][-1]
        self.assertEqual(c["status"], 200)
        self.assertEqual(c["stripped"], [])    # nothing for the gateway to strip


# --------------------------------------------------------------------- the request ----
class RequestShapeTests(Base):
    def test_sent_fields_are_only_the_allowed_ones(self):
        with llm.request_scope("act"):
            llm.chat([{"role": "user", "content": "hi", "debug": True, "reasoning_content": "x"}],
                     max_tokens=9999, temperature=0.3,
                     tools=[{"type": "function", "function": {"name": "f"}}], tool_choice="auto",
                     response_format={"type": "json_object"})
        req = GW.requests[0]
        body = req["body"]
        self.assertEqual(req["path"], "/v1/chat/completions")
        self.assertEqual(set(body), {"model", "messages", "max_tokens", "temperature", "tools", "tool_choice",
                                     "response_format"})
        self.assertEqual(body["model"], llm.ALLOWED_MODEL)
        self.assertEqual(body["max_tokens"], 4096)
        self.assertEqual(body["messages"], [{"role": "user", "content": "hi"}])
        self.assertIsNone(hp._validate_chat(dict(body)))
        self.assertFalse(set(body) & hp.REFUSED_FIELDS)
        self.assertTrue(set(body) <= hp.CHAT_FIELDS)
        self.assertNotIn("n", body)
        self.assertNotIn("stream", body)
        self.assertEqual(req["headers"]["Authorization"], "Bearer " + SENTINEL)

    def test_minimal_request_has_no_optional_fields(self):
        with llm.request_scope("answer"):
            llm.chat(self.user())
        self.assertEqual(set(GW.requests[0]["body"]), {"model", "messages", "max_tokens", "temperature"})

    def test_reasoning_effort_is_added_only_for_openrouter_host(self):
        def cfg(url):
            with mock.patch.dict(os.environ, {"OPENAI_BASE_URL": url}):
                return llm._get_config()
        self.assertTrue(cfg("https://openrouter.ai/api/v1").reasoning_none)
        self.assertFalse(cfg("https://openrouter.ai.example.test/v1").reasoning_none)
        self.assertFalse(cfg("http://localhost:8787/v1").reasoning_none)
        self.assertFalse(cfg("http://host.docker.internal:8787/v1").reasoning_none)
        p = llm._build_payload(cfg("https://openrouter.ai/api/v1"), self.user(), 100, 0.1, None, None, None)
        self.assertEqual(p["reasoning"], {"effort": "none"})
        p = llm._build_payload(cfg("http://localhost:8787/v1"), self.user(), 100, 0.1, None, None, None)
        self.assertNotIn("reasoning", p)

    def test_bad_inputs_are_refused_before_http(self):
        bad = [dict(messages=[]), dict(messages="hi"), dict(messages=[{"role": "user", "content": 5}]),
               dict(messages=[{"role": "user", "content": [{"type": "image_url", "image_url": {}}]}]),
               dict(messages=[{"content": "no role"}]), dict(messages=self.user(), max_tokens=0),
               dict(messages=self.user(), temperature=5), dict(messages=self.user(), tool_choice="auto"),
               dict(messages=self.user(), response_format="json"),
               dict(messages=[{"role": "user", "content": {"a": {1, 2}}}]),
               dict(messages=[{"role": "user", "content": "x", "tool_calls": [{"a": float("nan")}]}])]
        with llm.request_scope("act") as s:
            for kw in bad:
                with self.assertRaises(llm.BadRequest, msg=repr(kw)[:60]):
                    llm.chat(**kw)
            self.assertEqual(s.calls_used, 0)
        self.assertEqual(GW.requests, [])

    def test_result_fields(self):
        GW.reset(ok("hello there", usage={"prompt_tokens": 7, "completion_tokens": 2}, finish="length"))
        with llm.request_scope("answer"):
            r = llm.chat(self.user("hi"))
        self.assertEqual((r.text, r.finish_reason, r.tool_calls), ("hello there", "length", []))
        self.assertEqual(r.usage["prompt_tokens"], 7)
        self.assertEqual(r.est_input_tokens, llm.estimate_tokens(self.user("hi")))
        self.assertGreaterEqual(r.latency_s, 0)
        self.assertEqual(r.attempts, 1)

    def test_tool_calls_come_back(self):
        tc = [{"id": "c1", "type": "function", "function": {"name": "slack_send_message",
                                                           "arguments": "{\"channel\": \"#a\", \"text\": \"hi,\",}"}}]
        GW.reset(ok(None, tool_calls=tc, finish="tool_calls"))
        with llm.request_scope("act"):
            r = llm.chat(self.user(), tools=[{"type": "function", "function": {"name": "slack_send_message"}}])
        self.assertEqual(r.text, "")
        self.assertEqual(r.tool_calls, tc)
        self.assertEqual(llm.tool_call_arguments(r.tool_calls[0]), {"channel": "#a", "text": "hi,"})

    def test_empty_completion(self):
        for step in (ok(""), ok(None), ok("  \n"), ok("", tool_calls=[])):
            GW.reset(step)
            with llm.request_scope("answer"):
                with self.assertRaises(llm.EmptyCompletion) as cm:
                    llm.chat(self.user())
            self.assertEqual(cm.exception.kind, "empty_completion")
            self.assertEqual(len(GW.requests), 1)    # not retried

    def test_bad_200_bodies(self):
        for step in ({"status": 200, "raw": b"<html>nope</html>"}, {"status": 200, "json": {"choices": []}},
                     {"status": 200, "raw": b"[1,2]"}):
            GW.reset(step)
            with llm.request_scope("answer"):
                with self.assertRaises(llm.Unavailable) as cm:
                    llm.chat(self.user())
            self.assertEqual(cm.exception.kind, "bad_response")
            self.assertEqual(len(GW.requests), 1)

    def test_upstream_error_inside_200_is_retried_when_5xx(self):
        GW.reset({"status": 200, "json": {"error": {"code": 502, "message": "provider down"}}}, ok("recovered"))
        with llm.request_scope("answer"):
            r = llm.chat(self.user())
        self.assertEqual((r.text, r.attempts, len(GW.requests)), ("recovered", 2, 2))


# --------------------------------------------------------------- scope and budgets ----
class ScopeTests(Base):
    def test_limits_table(self):
        self.assertEqual((llm.LIMITS["message"].calls, llm.LIMITS["message"].tokens, llm.LIMITS["message"].seconds),
                         (2, 10000, 30.0))
        self.assertEqual((llm.LIMITS["answer"].calls, llm.LIMITS["answer"].tokens, llm.LIMITS["answer"].seconds),
                         (2, 4000, 30.0))
        self.assertEqual((llm.LIMITS["act"].calls, llm.LIMITS["act"].tokens, llm.LIMITS["act"].seconds),
                         (12, 60000, 90.0))
        self.assertEqual((llm.PER_CALL_CAP, llm.PER_CALL_GUARD, llm.ALLOWED_MODEL),
                         (8000, 7800, "deepseek/deepseek-v4.1-flash"))

    def test_no_scope_refuses_before_http(self):
        with self.assertRaises(llm.NoScope) as cm:
            llm.chat(self.user())
        self.assertEqual(cm.exception.kind, "no_scope")
        self.assertEqual(GW.requests, [])
        with self.assertRaises(llm.NoScope):
            llm.json_call(self.user())
        with llm.request_scope("answer"):
            pass
        self.assertIsNone(llm.current_scope())
        with self.assertRaises(llm.NoScope):
            llm.chat(self.user())

    def test_scopes_do_not_nest_and_kinds_are_checked(self):
        with llm.request_scope("answer"):
            with self.assertRaises(llm.ScopeError):
                with llm.request_scope("act"):
                    pass
        with self.assertRaises(llm.ScopeError):
            with llm.request_scope("bogus"):
                pass

    def test_overrides_can_only_tighten(self):
        with llm.request_scope("answer", max_calls=50, max_tokens=10 ** 6, limit_s=999) as s:
            self.assertEqual((s.max_calls, s.max_tokens, s.limit_s), (2, 4000, 30.0))
        with llm.request_scope("act", max_calls=1) as s:
            self.assertEqual(s.max_calls, 1)

    def test_message_call_budget(self):
        with llm.request_scope("message") as s:
            llm.chat(self.user())
            llm.chat(self.user())
            with self.assertRaises(llm.BudgetExhausted) as cm:
                llm.chat(self.user())
            self.assertEqual(cm.exception.info["reason"], "calls")
            self.assertEqual(cm.exception.status, 429)
            self.assertEqual((s.calls_used, llm.budget_left()["calls"]), (2, 0))
        self.assertEqual(len(GW.requests), 2)

    def test_answer_token_budget(self):
        with llm.request_scope("answer") as s:
            r = llm.chat(self.sized(2300))
            self.assertEqual(r.est_input_tokens, 2300)
            with self.assertRaises(llm.BudgetExhausted) as cm:
                llm.chat(self.sized(2300))
            self.assertEqual(cm.exception.info["reason"], "tokens")
            self.assertEqual(s.tokens_used, 2300)
            llm.chat(self.sized(1700))    # exactly fills 4000
            self.assertEqual(s.tokens_used, 4000)
        self.assertEqual(len(GW.requests), 2)

    def test_message_token_budget(self):
        with llm.request_scope("message"):
            llm.chat(self.sized(7000))
            with self.assertRaises(llm.BudgetExhausted):
                llm.chat(self.sized(3001))
        self.assertEqual(len(GW.requests), 1)

    def test_act_budget_twelve_calls_and_sixty_thousand_tokens(self):
        with llm.request_scope("act") as s:
            for _ in range(12):
                llm.chat(self.user())
            with self.assertRaises(llm.BudgetExhausted):
                llm.chat(self.user())
        self.assertEqual(len(GW.requests), 12)
        GW.reset()
        with llm.request_scope("act"):
            for _ in range(7):
                llm.chat(self.sized(7800))
            llm.chat(self.sized(5400))     # 7 * 7800 + 5400 = 60000
            with self.assertRaises(llm.BudgetExhausted):
                llm.chat(self.user("x" * 8))

    def test_per_call_guard_is_7800_and_nothing_is_truncated(self):
        with llm.request_scope("act") as s:
            with self.assertRaises(llm.TooLarge) as cm:
                llm.chat(self.sized(7801))
            self.assertEqual((cm.exception.status, cm.exception.kind), (413, "too_large"))
            self.assertEqual(s.calls_used, 0)
            self.assertEqual(GW.requests, [])
            r = llm.chat(self.sized(7800))
            self.assertEqual(r.est_input_tokens, 7800)
            sent = GW.requests[0]["body"]["messages"][0]["content"]
            self.assertEqual(len(sent), 4 * 7800)       # exactly what we built
            # between the guard and the gateway cap: still refused here
            with self.assertRaises(llm.TooLarge):
                llm.chat(self.sized(7900))
        self.assertEqual(len(GW.requests), 1)

    def test_guard_counts_tools_and_non_ascii(self):
        tools = [{"type": "function", "function": {"name": "f", "description": "d" * 4 * 5000,
                                                   "parameters": {"type": "object"}}}]
        with llm.request_scope("act"):
            with self.assertRaises(llm.TooLarge):
                llm.chat([{"role": "user", "content": DEVA * 150}], tools=tools)   # ~ 5000 + 150*len(DEVA)
        self.assertEqual(GW.requests, [])

    def test_call_timeout_is_time_left_minus_three_seconds(self):
        clock = [1000.0]
        seen = []

        def fake_post(cfg, data, timeout):
            seen.append(timeout)
            return 200, json.dumps(ok("x")["json"]).encode()

        with mock.patch.object(llm, "_now", lambda: clock[0]), mock.patch.object(llm, "_post", fake_post):
            with llm.request_scope("message") as s:
                self.assertEqual(s.call_timeout(), 27.0)
                clock[0] += 10
                llm.chat(self.user())
                self.assertEqual(s.call_timeout(), 17.0)
            with llm.request_scope("answer"):
                llm.chat(self.user())
            with llm.request_scope("act"):
                llm.chat(self.user())
        self.assertEqual(seen, [17.0, 27.0, 87.0])

    def test_no_time_left_is_refused_before_http(self):
        clock = [50.0]
        with mock.patch.object(llm, "_now", lambda: clock[0]):
            with llm.request_scope("answer") as s:
                clock[0] += 28.5     # 1.5 s left, minus the 3 s margin
                with self.assertRaises(llm.Timeout):
                    llm.chat(self.user())
                self.assertEqual(s.calls_used, 0)
        self.assertEqual(GW.requests, [])

    def test_scope_is_shared_by_threads_that_copy_the_context(self):
        results = []

        def work(ctx):
            try:
                ctx.run(llm.chat, self.user())
                results.append("ok")
            except llm.BudgetExhausted:
                results.append("budget")

        with llm.request_scope("message"):
            ts = [threading.Thread(target=work, args=(contextvars.copy_context(),)) for _ in range(4)]
            [t.start() for t in ts]
            [t.join() for t in ts]
        self.assertEqual(sorted(results), ["budget", "budget", "ok", "ok"])

    def test_a_thread_without_the_context_has_no_scope(self):
        out = []
        with llm.request_scope("message"):
            def work():
                try:
                    llm.chat(self.user())
                except llm.NoScope:
                    out.append("no_scope")
            t = threading.Thread(target=work)
            t.start()
            t.join()
        self.assertEqual(out, ["no_scope"])
        self.assertEqual(GW.requests, [])


# ------------------------------------------------------------------------ model ----
class ModelAndConfigTests(Base):
    def test_other_model_is_refused_before_http(self):
        with mock.patch.dict(os.environ, {"MODEL": "openai/some-other-model"}):
            with llm.request_scope("answer"):
                with self.assertRaises(llm.ModelForbidden) as cm:
                    llm.chat(self.user())
        self.assertEqual((cm.exception.status, cm.exception.kind), (403, "model_forbidden"))
        self.assertEqual(GW.requests, [])

    def test_allowed_or_blank_model_goes_through(self):
        for val in ("", llm.ALLOWED_MODEL, "  " + llm.ALLOWED_MODEL + " "):
            GW.reset()
            with mock.patch.dict(os.environ, {"MODEL": val}):
                with llm.request_scope("answer"):
                    llm.chat(self.user())
            self.assertEqual(GW.requests[0]["body"]["model"], llm.ALLOWED_MODEL)

    def test_missing_or_bad_base_url(self):
        for val, kind in (("", "no_base_url"), ("ftp://x/v1", "bad_base_url"), ("nonsense", "bad_base_url")):
            with mock.patch.dict(os.environ, {"OPENAI_BASE_URL": val}):
                with llm.request_scope("answer"):
                    with self.assertRaises(llm.Unavailable) as cm:
                        llm.chat(self.user())
            self.assertEqual(cm.exception.kind, kind)

    def test_env_is_read_at_call_time(self):
        with llm.request_scope("message"):
            llm.chat(self.user())
            with mock.patch.dict(os.environ, {"OPENAI_BASE_URL": f"http://127.0.0.1:{CLOSED_PORT}/v1"}):
                with self.assertRaises(llm.Unavailable):
                    llm.chat(self.user())

    def test_empty_key_sends_no_authorization_header(self):
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": ""}):
            with llm.request_scope("answer"):
                llm.chat(self.user())
        self.assertNotIn("Authorization", GW.requests[0]["headers"])


# --------------------------------------------------------- error mapping and retry ----
class ErrorMappingTests(Base):
    def test_gateway_4xx_mapping_and_no_retry(self):
        cases = [(400, llm.BadRequest, "bad_request"), (403, llm.ModelForbidden, "model_forbidden"),
                 (413, llm.TooLarge, "too_large"), (429, llm.BudgetExhausted, "budget_exhausted")]
        for status, cls, kind in cases:
            GW.reset(refuse(status, "template text"), ok("never reached"))
            with llm.request_scope("act") as s:
                with self.assertRaises(cls) as cm:
                    llm.chat(self.user())
                self.assertEqual((cm.exception.status, cm.exception.kind), (status, kind))
                self.assertEqual(len(GW.requests), 1, status)      # a 4xx is never retried
                self.assertEqual(s.calls_used, 0, status)          # and the gateway did not charge it
            self.assertIn("template text", str(cm.exception))

    def test_413_withheld_by_real_token_count_is_charged(self):
        GW.reset(refuse(413, "the model read 9000 prompt tokens; Response withheld."))
        with llm.request_scope("act") as s:
            with self.assertRaises(llm.TooLarge):
                llm.chat(self.user())
            self.assertEqual(s.calls_used, 1)

    def test_other_4xx_and_non_gateway_errors(self):
        GW.reset(refuse(401, "no", etype="auth"))
        with llm.request_scope("act") as s:
            with self.assertRaises(llm.BadRequest) as cm:
                llm.chat(self.user())
        self.assertEqual((cm.exception.status, cm.exception.kind), (401, "http_401"))
        self.assertNotIn("no", cm.exception.message.split())       # non-gateway error text is not surfaced
        GW.reset(refuse(400, "upstream said no", etype="invalid_request_error"))
        with llm.request_scope("act") as s:
            with self.assertRaises(llm.BadRequest):
                llm.chat(self.user())
            self.assertEqual(s.calls_used, 1)    # not the gateway's own refusal: the call was forwarded and charged

    def test_5xx_is_retried_once(self):
        GW.reset(refuse(502, "x", etype="upstream"), ok("second try"))
        with llm.request_scope("message") as s:
            r = llm.chat(self.user())
            self.assertEqual((r.text, r.attempts, s.calls_used), ("second try", 2, 2))
        self.assertEqual(len(GW.requests), 2)

    def test_only_one_retry(self):
        GW.reset({"status": 500, "raw": b"boom"}, {"status": 503, "raw": b"boom"}, ok("third"))
        with llm.request_scope("act"):
            with self.assertRaises(llm.Unavailable) as cm:
                llm.chat(self.user())
        self.assertEqual(cm.exception.status, 503)
        self.assertEqual(len(GW.requests), 2)

    def test_connection_drop_is_retried_once(self):
        GW.reset({"drop": True}, ok("after drop"))
        with llm.request_scope("answer"):
            r = llm.chat(self.user())
        self.assertEqual((r.text, len(GW.requests)), ("after drop", 2))
        GW.reset({"drop": True}, {"drop": True}, ok("never"))
        with llm.request_scope("answer"):
            with self.assertRaises(llm.Unavailable) as cm:
                llm.chat(self.user())
        self.assertEqual(cm.exception.kind, "connection_error")
        self.assertEqual(len(GW.requests), 2)

    def test_refused_connection_is_not_charged(self):
        with mock.patch.dict(os.environ, {"OPENAI_BASE_URL": f"http://127.0.0.1:{CLOSED_PORT}/v1"}):
            with llm.request_scope("act") as s:
                with self.assertRaises(llm.Unavailable) as cm:
                    llm.chat(self.user())
                self.assertEqual(cm.exception.kind, "connection_error")
                self.assertEqual(s.calls_used, 0)

    def test_no_retry_when_the_scope_has_no_second_call_left(self):
        with llm.request_scope("message") as s:
            llm.chat(self.user())                      # call 1 of 2
            GW.reset({"status": 500, "raw": b"x"}, ok("would have worked"))
            with self.assertRaises(llm.Unavailable):
                llm.chat(self.user())                  # call 2 of 2 fails; a retry would be call 3
            self.assertEqual(s.calls_used, 2)
        self.assertEqual(len(GW.requests), 1)

    def test_no_retry_when_its_tokens_do_not_fit(self):
        GW.reset({"status": 500, "raw": b"x"}, ok("would have worked"))
        with llm.request_scope("answer") as s:
            with self.assertRaises(llm.Unavailable):
                llm.chat(self.sized(2500))             # a retry would need 5000 of 4000
            self.assertEqual((s.calls_used, s.tokens_used), (1, 2500))
        self.assertEqual(len(GW.requests), 1)

    def test_redirects_are_not_followed(self):
        GW.reset({"redirect": f"http://127.0.0.1:{FAKE_PORT}/elsewhere"}, ok("followed"))
        with llm.request_scope("answer"):
            with self.assertRaises(llm.Unavailable) as cm:
                llm.chat(self.user())
        self.assertEqual((cm.exception.kind, cm.exception.status), ("redirect", 302))
        self.assertEqual(len(GW.requests), 1)


class DeadlineTests(Base):
    def setUp(self):
        super().setUp()
        for name, val in (("DEADLINE_MARGIN_S", 0.1), ("MIN_CALL_TIMEOUT_S", 0.1)):
            q = mock.patch.object(llm, name, val)
            q.start()
            self.addCleanup(q.stop)

    def test_slow_gateway_times_out_inside_the_limit_and_is_not_retried(self):
        GW.reset({"delay": 1.5, **ok("too late")}, ok("retry would answer"))
        t0 = time.monotonic()
        with llm.request_scope("answer", limit_s=0.6) as s:     # per-call timeout 0.5 s
            with self.assertRaises(llm.Timeout) as cm:
                llm.chat(self.user())
        took = time.monotonic() - t0
        self.assertEqual(cm.exception.kind, "timeout")
        self.assertLess(took, 1.2)
        self.assertGreater(took, 0.4)
        self.assertEqual(s.calls_used, 1)       # forwarded, so charged
        self.assertEqual(len(GW.requests), 1)   # no time left for a retry

    def test_expired_scope_is_refused_without_a_request(self):
        with llm.request_scope("answer", limit_s=0.05):
            with self.assertRaises(llm.Timeout):
                llm.chat(self.user())
        self.assertEqual(GW.requests, [])


# ------------------------------------------------------------------------- JSON ----
class JsonParseTests(unittest.TestCase):
    def test_parse_variants(self):
        P = llm.parse_json_loose
        self.assertEqual(P('{"a": 1}'), {"a": 1})
        self.assertEqual(P('  [1, 2, 3]\n'), [1, 2, 3])
        self.assertEqual(P('```json\n{"a": [1, 2]}\n```'), {"a": [1, 2]})
        self.assertEqual(P('```\n{"a": 1}\n```'), {"a": 1})
        self.assertEqual(P('Sure! Here it is:\n```json\n{"a": 1}\n```\nHope that helps.'), {"a": 1})
        self.assertEqual(P('Result: {"a": {"b": [1, 2]}} done'), {"a": {"b": [1, 2]}})
        self.assertEqual(P('{"a": 1, "b": [1, 2,],}'), {"a": 1, "b": [1, 2]})
        self.assertEqual(P('```json\n{"a": 1,\n}\n```'), {"a": 1})
        self.assertEqual(P('{"text": "keep , } and ,] inside", "n": 2,}'), {"text": "keep , } and ,] inside", "n": 2})
        self.assertEqual(P('{"q": "say \\"hi\\" {not json}", "k": 1}'), {"q": 'say "hi" {not json}', "k": 1})
        self.assertEqual(P('```json\n{"a": 1}'), {"a": 1})              # fence never closed
        self.assertEqual(P('﻿{"a": "' + DEVA + '"}'), {"a": DEVA})
        self.assertEqual(P('[mock proxy] then {"ok": true}'), {"ok": True})

    def test_parse_rejects(self):
        P = llm.parse_json_loose
        for bad in ("", "no json at all", "42", '"just a string"', "true", '{"a": 1', "{'a': 1}",
                    "[mock proxy] no upstream model was called", '{"b": 2'):
            with self.assertRaises(ValueError, msg=bad):
                P(bad)
        with self.assertRaises(ValueError):
            P("[1, 2]", expect=(dict,))
        self.assertEqual(P("42", expect=(int,)), 42)


class JsonCallTests(Base):
    def test_clean_reply_one_call(self):
        GW.reset(ok('{"store": true}'))
        with llm.request_scope("message"):
            self.assertEqual(llm.json_call(self.user("x")), {"store": True})
        self.assertEqual(len(GW.requests), 1)
        self.assertNotIn("response_format", GW.requests[0]["body"])

    def test_json_mode_sends_response_format(self):
        GW.reset(ok('{"a": 1}'))
        with llm.request_scope("message"):
            llm.json_call(self.user("x"), json_mode=True)
        self.assertEqual(GW.requests[0]["body"]["response_format"], {"type": "json_object"})

    def test_reasks_once_with_the_bad_reply(self):
        GW.reset(ok("Sorry, here you go: {oops"), ok('{"a": 1,}'))
        with llm.request_scope("message") as s:
            value, results = llm.json_call_ex(self.user("x"))
            self.assertEqual(s.calls_used, 2)
        self.assertEqual(value, {"a": 1})
        self.assertEqual(len(results), 2)
        second = GW.requests[1]["body"]["messages"]
        self.assertEqual([m["role"] for m in second], ["user", "assistant", "user"])
        self.assertEqual(second[1]["content"], "Sorry, here you go: {oops")

    def test_reasks_at_most_once(self):
        GW.reset(ok("bad one"), ok("bad two"), ok('{"a": 1}'))
        with llm.request_scope("act"):
            with self.assertRaises(llm.InvalidJSON) as cm:
                llm.json_call(self.user("x"))
        self.assertEqual(cm.exception.info["reason"], "still_invalid")
        self.assertEqual(len(GW.requests), 2)

    def test_no_reask_when_the_budget_does_not_remain(self):
        GW.reset(ok("not json " * 20), ok('{"a": 1}'))
        with llm.request_scope("answer"):      # 4000 tokens: first call 3000, the re-ask would need more
            with self.assertRaises(llm.InvalidJSON) as cm:
                llm.json_call(self.sized(3000))
        self.assertEqual(cm.exception.info["reason"], "no_budget")
        self.assertEqual(len(GW.requests), 1)
        GW.reset(ok("bad"), ok('{"a": 1}'))
        with llm.request_scope("message", max_calls=1):   # no second call left
            with self.assertRaises(llm.InvalidJSON):
                llm.json_call(self.user("x"))
        self.assertEqual(len(GW.requests), 1)

    def test_http_errors_propagate_untouched(self):
        GW.reset(refuse(429, "budget"))
        with llm.request_scope("answer"):
            with self.assertRaises(llm.BudgetExhausted):
                llm.json_call(self.user("x"))


# ------------------------------------------------------- secrets, logs, self test ----
class SecretTests(Base):
    def _everything(self, exc, scope=None):
        parts = [str(exc), repr(exc), repr(exc.args), repr(getattr(exc, "info", "")), repr(vars(exc)),
                 "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))]
        try:
            parts.append(repr(llm._get_config()))
        except llm.LLMError as e:
            parts.append(repr(e))
        if scope is not None:
            parts.append(repr(scope))
        return "\n".join(parts)

    def test_key_appears_nowhere(self):
        log = os.path.join(os.environ.get("TMPDIR", "/tmp"), f"llm_test_{os.getpid()}.jsonl")
        self.addCleanup(lambda: os.path.exists(log) and os.remove(log))
        echo = {"error": {"message": "bad auth for " + SENTINEL, "type": "upstream"}}
        scenarios = [
            ("ok", [ok("fine")]),
            ("401 echo", [{"status": 401, "json": echo}]),
            ("500 echo", [{"status": 500, "json": echo}, {"status": 500, "json": echo}]),
            ("gateway message with the key", [refuse(400, "you sent " + SENTINEL)]),
            ("garbage 200", [{"status": 200, "raw": SENTINEL.encode()}]),
        ]
        os.environ["LLM_LOG"] = log
        os.environ["LLM_LOG_CONTENT"] = "1"
        seen_ok = False
        for name, steps in scenarios:
            GW.reset(*steps)
            with llm.request_scope("act") as s:
                try:
                    r = llm.chat([{"role": "user", "content": "hello"}], tag=name)
                    seen_ok = True
                    self.assertNotIn(SENTINEL, repr(r), name)
                except llm.LLMError as e:
                    self.assertNotIn(SENTINEL, self._everything(e, s), name)
                    if name == "gateway message with the key":
                        self.assertIn("[redacted]", str(e))
                self.assertNotIn(SENTINEL, repr(s))
        self.assertTrue(seen_ok)
        self.assertEqual(GW.requests[0]["headers"].get("Authorization"), "Bearer " + SENTINEL)
        # refusals before any request
        for env, expect in (({"MODEL": "other/model"}, llm.ModelForbidden), ({"OPENAI_BASE_URL": ""}, llm.Unavailable)):
            with mock.patch.dict(os.environ, env):
                with llm.request_scope("act") as s:
                    with self.assertRaises(expect) as cm:
                        llm.chat(self.user())
                    self.assertNotIn(SENTINEL, self._everything(cm.exception, s))
        with self.assertRaises(llm.NoScope) as cm:
            llm.chat(self.user())
        self.assertNotIn(SENTINEL, self._everything(cm.exception))
        with mock.patch.dict(os.environ, {"OPENAI_BASE_URL": f"http://127.0.0.1:{CLOSED_PORT}/v1"}):
            with llm.request_scope("act") as s:
                with self.assertRaises(llm.Unavailable) as cm:
                    llm.chat(self.user())
                self.assertNotIn(SENTINEL, self._everything(cm.exception, s))
        with open(log, encoding="utf-8") as f:
            text = f.read()
        self.assertGreater(len(text.splitlines()), 5)
        self.assertNotIn(SENTINEL, text)

    def test_key_is_redacted_even_in_content_logging(self):
        log = os.path.join(os.environ.get("TMPDIR", "/tmp"), f"llm_test_c_{os.getpid()}.jsonl")
        self.addCleanup(lambda: os.path.exists(log) and os.remove(log))
        os.environ["LLM_LOG"] = log
        os.environ["LLM_LOG_CONTENT"] = "1"
        GW.reset(ok("the key is " + SENTINEL))
        with llm.request_scope("answer"):
            llm.chat(self.user("my key is " + SENTINEL))
        with open(log, encoding="utf-8") as f:
            text = f.read()
        self.assertNotIn(SENTINEL, text)
        self.assertIn("[redacted]", text)

    def test_short_dev_keys_are_not_redacted(self):
        with mock.patch.dict(os.environ, {"OPENAI_API_KEY": "x"}):
            self.assertEqual(llm._redact("explicit text"), "explicit text")


class LogTests(Base):
    def _read(self, path):
        with open(path, encoding="utf-8") as f:
            return [json.loads(line) for line in f if line.strip()]

    def test_log_has_metadata_only_by_default(self):
        log = os.path.join(os.environ.get("TMPDIR", "/tmp"), f"llm_test_l_{os.getpid()}.jsonl")
        self.addCleanup(lambda: os.path.exists(log) and os.remove(log))
        os.environ["LLM_LOG"] = log
        GW.reset(ok("SECRET-ANSWER-TEXT"), {"status": 500, "raw": b"x"}, ok("again"))
        with llm.request_scope("answer"):
            llm.chat(self.user("SECRET-QUESTION-TEXT"), tag="t1")
            with self.assertRaises(llm.BudgetExhausted):
                llm.chat(self.sized(4000), tag="t2")
        rows = self._read(log)
        self.assertEqual(len(rows), 2)
        self.assertEqual((rows[0]["kind"], rows[0]["tag"], rows[0]["status"], rows[0]["outcome"]), ("answer", "t1", 200, "ok"))
        self.assertEqual(rows[0]["est_tokens"], llm.estimate_tokens(self.user("SECRET-QUESTION-TEXT")))
        self.assertIn("latency_s", rows[0])
        self.assertEqual(rows[1]["outcome"], "refused:budget_exhausted")
        with open(log, encoding="utf-8") as f:
            raw = f.read()
        self.assertNotIn("SECRET", raw)
        self.assertNotIn("messages", raw)

    def test_log_content_is_opt_in(self):
        log = os.path.join(os.environ.get("TMPDIR", "/tmp"), f"llm_test_k_{os.getpid()}.jsonl")
        self.addCleanup(lambda: os.path.exists(log) and os.remove(log))
        os.environ["LLM_LOG"] = log
        os.environ["LLM_LOG_CONTENT"] = "1"
        GW.reset(ok("THE-ANSWER"))
        with llm.request_scope("answer"):
            llm.chat(self.user("THE-QUESTION " + DEVA))
        row = self._read(log)[0]
        self.assertEqual(row["messages"][0]["content"], "THE-QUESTION " + DEVA)
        self.assertEqual(row["response"]["text"], "THE-ANSWER")

    def test_unwritable_log_never_breaks_a_call(self):
        os.environ["LLM_LOG"] = "/proc/definitely/not/writable/llm.jsonl"
        with llm.request_scope("answer"):
            self.assertEqual(llm.chat(self.user()).text, "fine")


class HygieneTests(unittest.TestCase):
    def test_source_has_no_harness_import_third_party_http_or_hardcoded_endpoint(self):
        import re
        with open(llm.__file__, encoding="utf-8") as f:
            src = f.read()
        self.assertIsNone(re.search(r"^\s*(from|import)\s+harness\b", src, re.M))
        self.assertIsNone(re.search(r"^\s*(from|import)\s+(requests|httpx|openai|aiohttp|urllib3)\b", src, re.M))
        hardcoded = re.compile(r"(sk-or-v1-[A-Za-z0-9]{10,}|sk-ant-[A-Za-z0-9-]{10,}|sk-proj-[A-Za-z0-9]{10,}|"
                               r"api\.anthropic\.com|api\.openai\.com|generativelanguage\.googleapis\.com)")
        self.assertIsNone(hardcoded.search(src))
        self.assertNotIn("OPENROUTER_API_KEY", src)


class SelfTestTests(Base):
    def run_main(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc = llm.main(["--selftest"])
        return rc, buf.getvalue()

    def test_ok(self):
        rc, out = self.run_main()
        self.assertEqual((rc, out.split()[0]), (0, "OK"))
        self.assertNotIn(SENTINEL, out)
        body = GW.requests[0]["body"]
        self.assertLess(llm.estimate_tokens(body["messages"]), 100)
        self.assertLessEqual(body["max_tokens"], 100)
        self.assertEqual(len(GW.requests), 1)

    def test_fail_never_shows_the_key(self):
        GW.reset({"status": 500, "raw": SENTINEL.encode()}, {"status": 500, "raw": SENTINEL.encode()})
        rc, out = self.run_main()
        self.assertEqual((rc, out.split()[0]), (1, "FAIL"))
        self.assertNotIn(SENTINEL, out)
        with mock.patch.dict(os.environ, {"OPENAI_BASE_URL": ""}):
            rc, out = self.run_main()
        self.assertEqual((rc, out.strip()), (1, "FAIL no_base_url"))


if __name__ == "__main__":
    unittest.main()
