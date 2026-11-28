"""engine/llm.py - the only door to the model.

Every model call the engine makes goes through chat() or json_call() in this file, inside a
request_scope(kind).  What it does, and what it refuses to do:

  * Reads OPENAI_BASE_URL, OPENAI_API_KEY and MODEL at call time.  Only the one allowed model is
    ever sent; any other MODEL value is refused before any HTTP (ModelForbidden).
  * Mirrors the gateway's own input estimate (estimate_tokens) so the engine knows what a call
    will cost before it spends it.  The estimate is the harness metric: ASCII chars // 4 plus one
    per non-ASCII character, over message text, names, tool-call arguments, tool results, the
    tools schemas, response_format, stop and tool_choice.
  * request_scope("message" | "answer" | "act") carries the request budget in a contextvar
    (calls, input tokens, wall-clock).  A call outside a scope, over a budget, or over the
    per-call guard raises a typed error BEFORE any HTTP.  Nothing here ever truncates or
    summarises: what is sent is what the caller built.
  * One retry on connection error, 5xx or timeout, only when another call and its tokens still
    fit in the scope and time remains.  A 4xx is never retried.
  * Typed errors carry .status and .kind and never contain request text or the API key.
  * Standard library only (urllib).  Does not import harness at runtime.

Optional JSONL call log: set LLM_LOG=<path>.  Each HTTP attempt writes kind, tag, estimated
tokens, latency, status.  Message content is logged only with LLM_LOG_CONTENT=1.

Self test (one call under 100 tokens through OPENAI_BASE_URL; prints OK or FAIL, never a key):
    OPENAI_BASE_URL=... OPENAI_API_KEY=... python -m engine.llm --selftest
"""
from __future__ import annotations

import contextlib
import contextvars
import dataclasses
import http.client
import json
import os
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple
from urllib.parse import urlparse

__all__ = [
    "ALLOWED_MODEL", "PER_CALL_CAP", "PER_CALL_GUARD", "MAX_OUTPUT_TOKENS", "LIMITS",
    "LLMError", "ModelForbidden", "TooLarge", "BudgetExhausted", "Timeout", "Unavailable",
    "EmptyCompletion", "BadRequest", "ScopeError", "NoScope", "InvalidJSON",
    "LLMResult", "RequestScope", "request_scope", "current_scope", "budget_left",
    "approx_tokens", "billable_text", "estimate_tokens",
    "chat", "json_call", "json_call_ex", "parse_json_loose", "tool_call_arguments",
]

# ------------------------------------------------------------------ constants ----
ALLOWED_MODEL = "deepseek/deepseek-v4.1-flash"
PER_CALL_CAP = 8000            # the gateway refuses (413) above this
PER_CALL_GUARD = 7800          # we refuse above this, before any HTTP
MAX_OUTPUT_TOKENS = 4096       # the gateway clamps above this
DEADLINE_MARGIN_S = 3.0        # per-call timeout = time left in the request limit minus this
MIN_CALL_TIMEOUT_S = 1.0       # a call with less than this to live is not worth the budget it burns
RETRY_BACKOFF_S = 0.25
MAX_BODY_BYTES = 4_000_000


@dataclasses.dataclass(frozen=True)
class ScopeLimits:
    calls: int
    tokens: int
    seconds: float


LIMITS: Dict[str, ScopeLimits] = {
    "message": ScopeLimits(calls=2, tokens=10_000, seconds=30.0),
    "answer": ScopeLimits(calls=2, tokens=4_000, seconds=30.0),
    "act": ScopeLimits(calls=12, tokens=60_000, seconds=90.0),
}

_MSG_FIELDS = ("role", "content", "name", "tool_calls", "tool_call_id")


def _now() -> float:
    return time.monotonic()


# --------------------------------------------------------------------- errors ----
def _redact(text: str) -> str:
    """Remove the API key from text that may be shown or stored.  Keys under 8 characters
    (local dev placeholders) are not redacted: replacing them would mangle ordinary text."""
    key = os.environ.get("OPENAI_API_KEY", "")
    if len(key) >= 8 and key in text:
        text = text.replace(key, "[redacted]")
    return text


def _clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[:n] + "..."


class LLMError(Exception):
    """Base of every error raised here.  .status is an HTTP-style code (or None), .kind a short
    stable string.  The message never contains request text or the API key."""

    kind = "llm_error"
    default_status: Optional[int] = None

    def __init__(self, message: str = "", *, status: Optional[int] = None,
                 kind: Optional[str] = None, **info: Any) -> None:
        message = _clip(_redact(str(message)), 300)
        super().__init__(message)
        self.message = message
        self.status = status if status is not None else self.default_status
        if kind:
            self.kind = kind
        self.info = {k: v for k, v in info.items() if isinstance(v, (int, float, str, bool, type(None)))}
        self.logged = False

    def __str__(self) -> str:
        st = f" {self.status}" if self.status else ""
        return f"[{self.kind}{st}] {self.message}"

    def __repr__(self) -> str:
        return f"{type(self).__name__}(kind={self.kind!r}, status={self.status!r}, message={self.message!r})"


class ModelForbidden(LLMError):
    kind = "model_forbidden"
    default_status = 403


class TooLarge(LLMError):
    kind = "too_large"
    default_status = 413


class BudgetExhausted(LLMError):
    kind = "budget_exhausted"
    default_status = 429


class Timeout(LLMError):
    kind = "timeout"


class Unavailable(LLMError):
    kind = "unavailable"


class EmptyCompletion(LLMError):
    kind = "empty_completion"
    default_status = 200


class BadRequest(LLMError):
    kind = "bad_request"
    default_status = 400


class ScopeError(LLMError):
    kind = "scope_error"


class NoScope(ScopeError):
    kind = "no_scope"


class InvalidJSON(LLMError):
    kind = "invalid_json"
    default_status = 200


# --------------------------------------------------------------- the estimator ----
def approx_tokens(text: str) -> int:
    """Same value as harness.common.approx_tokens: ASCII chars // 4 + one per non-ASCII char, min 1."""
    ascii_n = len(text) if text.isascii() else len(text.encode("ascii", "ignore"))
    return max(1, ascii_n // 4 + (len(text) - ascii_n))


def _msg_text(m: dict) -> str:
    c = m.get("content", "")
    if isinstance(c, list):
        c = " ".join(p.get("text", "") for p in c if isinstance(p, dict))
    return str(c or "")


def billable_text(messages: Sequence[dict], tools: Any = None, response_format: Any = None,
                  stop: Any = None, tool_choice: Any = None) -> str:
    """Everything the model reads, as one string.  Mirrors billable_text in harness/proxy.py:
    each message's content (text parts joined by a space), name, tool_call_id and
    json.dumps(tool_calls); then tools, response_format, stop, tool_choice; joined by one space."""
    parts: List[str] = []
    for m in messages or []:
        parts.append(_msg_text(m))
        for k in ("name", "tool_call_id"):
            if m.get(k):
                parts.append(str(m[k]))
        if m.get("tool_calls"):
            parts.append(json.dumps(m["tool_calls"], ensure_ascii=False))
    for val in (tools, response_format, stop, tool_choice):
        if val:
            parts.append(json.dumps(val, ensure_ascii=False))
    return " ".join(parts)


def estimate_tokens(obj: Any = None, *, tools: Any = None, response_format: Any = None,
                    tool_choice: Any = None, stop: Any = None) -> int:
    """The gateway's input estimate for a chat request.

    obj is a list of messages, a whole request dict (messages/tools/response_format/stop/
    tool_choice are read from it), or a plain string (counted as one message)."""
    if isinstance(obj, dict):
        messages = obj.get("messages") or []
        tools = tools or obj.get("tools")
        response_format = response_format or obj.get("response_format")
        tool_choice = tool_choice or obj.get("tool_choice")
        stop = stop or obj.get("stop")
    elif isinstance(obj, str):
        messages = [{"role": "user", "content": obj}]
    else:
        messages = obj or []
    return approx_tokens(billable_text(messages, tools, response_format, stop, tool_choice))


# --------------------------------------------------------------- request scope ----
class RequestScope:
    """Budget of one /message, /answer or /act request.  Thread-safe: calls made from worker
    threads that share this scope (copy the context into the thread) draw on the same budget."""

    def __init__(self, kind: str, max_calls: int, max_tokens: int, limit_s: float, started: float) -> None:
        self.kind = kind
        self.max_calls = max_calls
        self.max_tokens = max_tokens
        self.limit_s = limit_s
        self.started = started
        self._lock = threading.Lock()
        self._calls = 0
        self._tokens = 0

    @property
    def calls_used(self) -> int:
        return self._calls

    @property
    def tokens_used(self) -> int:
        return self._tokens

    def time_left(self) -> float:
        return self.started + self.limit_s - _now()

    def call_timeout(self) -> float:
        """Seconds a single call may take: the time left in the request limit minus the margin."""
        return self.time_left() - DEADLINE_MARGIN_S

    def remaining(self) -> Dict[str, float]:
        with self._lock:
            return {"calls": self.max_calls - self._calls, "tokens": self.max_tokens - self._tokens,
                    "seconds": round(self.time_left(), 3)}

    def can_afford(self, est: int) -> bool:
        """True when one more call of `est` tokens fits the call, token, per-call and time limits."""
        with self._lock:
            return (est <= PER_CALL_GUARD and self._calls + 1 <= self.max_calls
                    and self._tokens + est <= self.max_tokens
                    and self.call_timeout() >= MIN_CALL_TIMEOUT_S)

    def reserve(self, est: int) -> None:
        """Charge one call of `est` tokens, or raise BudgetExhausted without charging."""
        with self._lock:
            if self._calls + 1 > self.max_calls:
                raise BudgetExhausted(
                    f"call budget of this {self.kind} request is used up "
                    f"({self._calls} of {self.max_calls})", reason="calls",
                    calls_used=self._calls, calls_max=self.max_calls)
            if self._tokens + est > self.max_tokens:
                raise BudgetExhausted(
                    f"input-token budget of this {self.kind} request: {self._tokens} of "
                    f"{self.max_tokens} used, this call needs ~{est}", reason="tokens",
                    tokens_used=self._tokens, tokens_max=self.max_tokens, est_tokens=est)
            self._calls += 1
            self._tokens += est

    def refund(self, est: int) -> None:
        with self._lock:
            self._calls = max(0, self._calls - 1)
            self._tokens = max(0, self._tokens - est)

    def __repr__(self) -> str:
        return (f"RequestScope(kind={self.kind!r}, calls={self._calls}/{self.max_calls}, "
                f"tokens={self._tokens}/{self.max_tokens}, limit_s={self.limit_s})")


_SCOPE: "contextvars.ContextVar[Optional[RequestScope]]" = contextvars.ContextVar("engine_llm_scope", default=None)


@contextlib.contextmanager
def request_scope(kind: str, *, started_at: Optional[float] = None, limit_s: Optional[float] = None,
                  max_calls: Optional[int] = None, max_tokens: Optional[int] = None) -> Iterator[RequestScope]:
    """Open the budget of one request.  kind is message, answer or act.

    The keyword overrides can only tighten the limits (they are clamped to the defaults);
    started_at is a time.monotonic() value for when the request really began."""
    lim = LIMITS.get(kind)
    if lim is None:
        raise ScopeError("unknown request kind (expected message, answer or act)")
    if _SCOPE.get() is not None:
        raise ScopeError("a request scope is already open here; scopes do not nest")
    scope = RequestScope(
        kind,
        lim.calls if max_calls is None else max(0, min(int(max_calls), lim.calls)),
        lim.tokens if max_tokens is None else max(0, min(int(max_tokens), lim.tokens)),
        lim.seconds if limit_s is None else max(0.0, min(float(limit_s), lim.seconds)),
        _now() if started_at is None else float(started_at))
    token = _SCOPE.set(scope)
    try:
        yield scope
    finally:
        _SCOPE.reset(token)


def current_scope() -> Optional[RequestScope]:
    return _SCOPE.get()


def budget_left() -> Optional[Dict[str, float]]:
    """{"calls", "tokens", "seconds"} left in the open scope, or None outside one."""
    s = _SCOPE.get()
    return s.remaining() if s else None


def _require_scope() -> RequestScope:
    s = _SCOPE.get()
    if s is None:
        raise NoScope("model call outside a request scope; wrap it in request_scope(kind)")
    return s


# ---------------------------------------------------------------------- config ----
@dataclasses.dataclass(frozen=True)
class _Config:
    url: str
    key: str = dataclasses.field(repr=False)
    reasoning_none: bool
    loopback: bool


def _get_config() -> _Config:
    model = os.environ.get("MODEL", "").strip() or ALLOWED_MODEL
    if model != ALLOWED_MODEL:
        raise ModelForbidden("MODEL is set to a model other than the allowed one "
                             f"({_clip(model, 60)!r}); refused before any request")
    base = os.environ.get("OPENAI_BASE_URL", "").strip().rstrip("/")
    if not base:
        raise Unavailable("OPENAI_BASE_URL is not set", kind="no_base_url")
    p = urlparse(base)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise Unavailable("OPENAI_BASE_URL is not an http(s) URL", kind="bad_base_url")
    host = p.hostname.lower()
    return _Config(url=base + "/chat/completions", key=os.environ.get("OPENAI_API_KEY", ""),
                   reasoning_none=(host == "openrouter.ai"),
                   loopback=host in ("localhost", "127.0.0.1", "::1"))


# --------------------------------------------------------------- request build ----
def _clean_messages(messages: Any) -> List[dict]:
    if not isinstance(messages, (list, tuple)) or not messages:
        raise BadRequest("messages must be a non-empty list")
    out = []
    for m in messages:
        if not isinstance(m, dict):
            raise BadRequest("every message must be an object")
        if not isinstance(m.get("role"), str) or not m["role"]:
            raise BadRequest("every message needs a string role")
        c = m.get("content")
        if isinstance(c, (list, tuple)):
            for part in c:
                if (not isinstance(part, dict) or part.get("type", "text") != "text"
                        or not isinstance(part.get("text", ""), str)):
                    raise BadRequest("only text content parts are allowed")
        elif c is not None and not isinstance(c, str):
            raise BadRequest("message content must be a string or a list of text parts")
        out.append({k: m[k] for k in _MSG_FIELDS if k in m})
    return out


def _build_payload(cfg: _Config, messages: Any, max_tokens: Any, temperature: Any, tools: Any,
                   tool_choice: Any, response_format: Any) -> dict:
    if isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens < 1:
        raise BadRequest("max_tokens must be a positive integer")
    if isinstance(temperature, bool) or not isinstance(temperature, (int, float)) or not 0 <= temperature <= 2:
        raise BadRequest("temperature must be a number from 0 to 2")
    payload: Dict[str, Any] = {
        "model": ALLOWED_MODEL,
        "messages": _clean_messages(messages),
        "max_tokens": min(max_tokens, MAX_OUTPUT_TOKENS),
        "temperature": temperature,
    }
    if tools:
        if not isinstance(tools, (list, tuple)) or not all(isinstance(t, dict) for t in tools):
            raise BadRequest("tools must be a list of objects")
        payload["tools"] = list(tools)
    if tool_choice is not None:
        if not tools:
            raise BadRequest("tool_choice needs tools")
        payload["tool_choice"] = tool_choice
    if response_format:
        if not isinstance(response_format, dict):
            raise BadRequest("response_format must be an object")
        payload["response_format"] = response_format
    if cfg.reasoning_none:
        payload["reasoning"] = {"effort": "none"}
    return payload


# ------------------------------------------------------------------- transport ----
class _TransportFailure(Exception):
    def __init__(self, kind: str, not_sent: bool = False, detail: str = "") -> None:
        super().__init__(kind)
        self.kind = kind            # "timeout" | "connection" | "unexpected"
        self.not_sent = not_sent    # failed before the request could have reached the gateway
        self.detail = detail


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect would replay the request, key included, somewhere we did not choose."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:  # type: ignore[override]
        return None


def _opener(loopback: bool) -> urllib.request.OpenerDirector:
    handlers: List[Any] = [_NoRedirect()]
    if loopback:
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers)


def _is_timeout(e: BaseException) -> bool:
    if isinstance(e, (socket.timeout, TimeoutError)):
        return True
    if isinstance(e, urllib.error.URLError):
        r = e.reason
        return isinstance(r, (socket.timeout, TimeoutError)) or "timed out" in str(r).lower()
    return "timed out" in str(e).lower()


def _post(cfg: _Config, data: bytes, timeout: float) -> Tuple[int, bytes]:
    """POST once.  Returns (status, body) for ANY HTTP status.  Raises _TransportFailure for
    timeouts and connection problems.  The call runs in a helper thread so the deadline is a
    hard total, not a per-recv timeout."""
    box: Dict[str, Any] = {}

    def run() -> None:
        try:
            req = urllib.request.Request(cfg.url, data=data, method="POST")
            req.add_header("Content-Type", "application/json")
            if cfg.key:
                req.add_header("Authorization", f"Bearer {cfg.key}")
            try:
                with _opener(cfg.loopback).open(req, timeout=timeout) as r:
                    box["ok"] = (r.status, r.read(MAX_BODY_BYTES))
            except urllib.error.HTTPError as e:
                try:
                    box["ok"] = (e.code, e.read(MAX_BODY_BYTES))
                finally:
                    e.close()
        except Exception as e:  # noqa: BLE001 - classified below
            box["err"] = e

    t = threading.Thread(target=run, name="engine-llm-http", daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():
        raise _TransportFailure("timeout")
    if "ok" in box:
        return box["ok"]
    e = box.get("err")
    if e is not None and _is_timeout(e):
        raise _TransportFailure("timeout")
    reason = e.reason if isinstance(e, urllib.error.URLError) else e
    if isinstance(reason, (ConnectionRefusedError, socket.gaierror)):
        raise _TransportFailure("connection", not_sent=True, detail=type(reason).__name__)
    if isinstance(e, (OSError, http.client.HTTPException)):
        raise _TransportFailure("connection", detail=type(reason).__name__)
    raise _TransportFailure("unexpected", detail=type(e).__name__)


# --------------------------------------------------------------- response mapping ----
def _error_fields(body: bytes) -> Tuple[str, str]:
    try:
        obj = json.loads(body)
    except Exception:  # noqa: BLE001
        return "", ""
    err = obj.get("error") if isinstance(obj, dict) else None
    if isinstance(err, dict):
        return str(err.get("type") or ""), str(err.get("message") or "")
    return "", str(err or "")


def _map_http(status: int, body: bytes) -> Tuple[LLMError, bool, bool]:
    """(error, retryable, charged).  `charged` says whether the gateway counted the call."""
    etype, msg = _error_fields(body)
    ours = etype == "proxy_rejected"          # the gateway's own refusals carry template text only
    detail = msg if ours else ""
    kw: Dict[str, Any] = {"status": status}
    if status == 403:
        err: LLMError = ModelForbidden(detail or "the gateway refused the model", **kw)
    elif status == 413:
        err = TooLarge(detail or "the gateway refused the request size", **kw)
    elif status == 429:
        err = BudgetExhausted(detail or "the gateway refused the call (budget or rate)", reason="gateway", **kw)
    elif status == 400:
        err = BadRequest(detail or "the gateway rejected the request", **kw)
    elif status >= 500:
        err = Unavailable(f"the gateway or upstream failed with HTTP {status}", **kw)
    elif 300 <= status < 400:
        err = Unavailable(f"unexpected redirect (HTTP {status}); not followed", kind="redirect", **kw)
    else:
        err = BadRequest(f"the gateway answered HTTP {status}", kind="http_%d" % status, **kw)
    not_charged = ours and (status in (400, 403, 429) or (status == 413 and "withheld" not in msg.lower()))
    return err, status >= 500, not not_charged


class _Embedded(Exception):
    def __init__(self, code: Optional[int]) -> None:
        super().__init__("embedded error")
        self.code = code


def _parse_ok(body: bytes) -> Tuple[str, list, str, dict]:
    try:
        obj = json.loads(body)
    except Exception:  # noqa: BLE001
        raise Unavailable("the gateway answered 200 with a body that is not JSON", kind="bad_response", status=200) from None
    if not isinstance(obj, dict):
        raise Unavailable("the gateway answered 200 with an unexpected body", kind="bad_response", status=200)
    choices = obj.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        err = obj.get("error")
        if isinstance(err, dict):
            code = err.get("code")
            raise _Embedded(code if isinstance(code, int) else None)
        raise Unavailable("the gateway answered 200 with no choices", kind="bad_response", status=200)
    choice = choices[0]
    msg = choice.get("message") if isinstance(choice.get("message"), dict) else {}
    content = msg.get("content")
    if isinstance(content, list):
        content = "".join(p.get("text", "") for p in content if isinstance(p, dict))
    text = content if isinstance(content, str) else ""
    tcs = msg.get("tool_calls")
    tool_calls = [tc for tc in tcs if isinstance(tc, dict)] if isinstance(tcs, list) else []
    usage = obj.get("usage") if isinstance(obj.get("usage"), dict) else {}
    return text, tool_calls, str(choice.get("finish_reason") or ""), usage


# ------------------------------------------------------------------------ log ----
_LOG_LOCK = threading.Lock()


def _log(scope: Optional[RequestScope], tag: str, attempt: int, est: Optional[int], latency: float,
         status: Optional[int], outcome: str, usage: Optional[dict] = None,
         messages: Any = None, response: Any = None) -> None:
    path = os.environ.get("LLM_LOG", "").strip()
    if not path:
        return
    try:
        rec: Dict[str, Any] = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "kind": scope.kind if scope else None,
            "tag": tag, "attempt": attempt, "est_tokens": est, "latency_s": round(latency, 3),
            "status": status, "outcome": outcome}
        if usage:
            rec["prompt_tokens"] = usage.get("prompt_tokens")
            rec["completion_tokens"] = usage.get("completion_tokens")
        if os.environ.get("LLM_LOG_CONTENT", "") == "1":
            rec["messages"] = messages
            rec["response"] = response
        line = _redact(json.dumps(rec, ensure_ascii=False, default=str))
        with _LOG_LOCK:
            d = os.path.dirname(path)
            if d:
                os.makedirs(d, exist_ok=True)
            with open(path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
    except Exception:  # noqa: BLE001 - logging must never break a call
        pass


# ------------------------------------------------------------------------ chat ----
@dataclasses.dataclass(frozen=True)
class LLMResult:
    text: str
    tool_calls: list
    finish_reason: str
    usage: dict
    est_input_tokens: int
    latency_s: float
    attempts: int = 1


def chat(messages: Sequence[dict], max_tokens: int = 1024, temperature: float = 0.2,
         tools: Optional[Sequence[dict]] = None, tool_choice: Any = None,
         response_format: Optional[dict] = None, *, tag: str = "") -> LLMResult:
    """One chat completion through the allowed model, inside the open request scope.

    Raises a typed LLMError (all before any HTTP when the cause is local): NoScope, ModelForbidden,
    Unavailable (no base URL), BadRequest, TooLarge (estimate over PER_CALL_GUARD),
    BudgetExhausted, Timeout; after HTTP: ModelForbidden/TooLarge/BudgetExhausted/BadRequest
    (the gateway's 403/413/429/400), Unavailable (5xx, connection), Timeout, EmptyCompletion."""
    scope = _require_scope()
    est: Optional[int] = None
    wire_messages: Any = None
    try:
        cfg = _get_config()
        payload = _build_payload(cfg, messages, max_tokens, temperature, tools, tool_choice, response_format)
        try:
            data = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode("utf-8")
            wire = json.loads(data)   # estimate what the gateway will parse, not what we hold
        except (TypeError, ValueError):
            raise BadRequest("the request is not JSON-serialisable") from None
        wire_messages = wire["messages"]
        est = estimate_tokens(wire_messages, tools=wire.get("tools"),
                              response_format=wire.get("response_format"), tool_choice=wire.get("tool_choice"))
        if est > PER_CALL_GUARD:
            raise TooLarge(f"request is ~{est} input tokens; the guard is {PER_CALL_GUARD} per call "
                           f"(the gateway cap is {PER_CALL_CAP})", est_tokens=est)
        return _send(scope, cfg, data, est, tag, wire_messages)
    except LLMError as e:
        if not e.logged:
            _log(scope, tag, 0, est, 0.0, e.status, "refused:" + e.kind, messages=wire_messages)
        raise


def _send(scope: RequestScope, cfg: _Config, data: bytes, est: int, tag: str, wire_messages: Any) -> LLMResult:
    t_start = _now()
    attempt = 0
    while True:
        attempt += 1
        timeout = scope.call_timeout()
        if timeout < MIN_CALL_TIMEOUT_S:
            raise Timeout(f"no time left in this {scope.kind} request for a model call "
                          f"({max(0.0, scope.time_left()):.1f}s left)")
        scope.reserve(est)
        t0 = _now()
        failure: Optional[LLMError] = None
        retryable = False
        try:
            status, body = _post(cfg, data, timeout)
        except _TransportFailure as tf:
            if tf.not_sent:
                scope.refund(est)
            if tf.kind == "timeout":
                failure = Timeout(f"the model call timed out after {timeout:.1f}s")
                retryable = True
            elif tf.kind == "connection":
                failure = Unavailable(f"could not reach the gateway ({tf.detail or 'connection error'})",
                                      kind="connection_error")
                retryable = True
            else:
                failure = Unavailable(f"transport error ({tf.detail})", kind="transport_error")
            _log(scope, tag, attempt, est, _now() - t0, None, failure.kind, messages=wire_messages)
        else:
            lat = _now() - t0
            if status == 200:
                try:
                    text, tool_calls, finish, usage = _parse_ok(body)
                except _Embedded as emb:
                    code = emb.code
                    failure = Unavailable(f"the upstream reported an error inside a 200 reply (code {code})",
                                          kind="upstream_error", status=code if code else 200)
                    retryable = bool(code and code >= 500)
                    _log(scope, tag, attempt, est, lat, 200, "upstream_error", messages=wire_messages)
                except LLMError as e:
                    e.logged = True
                    _log(scope, tag, attempt, est, lat, 200, e.kind, messages=wire_messages)
                    raise
                else:
                    if not text.strip() and not tool_calls:
                        err = EmptyCompletion("the model returned no text and no tool call",
                                              finish_reason=finish)
                        err.logged = True
                        _log(scope, tag, attempt, est, lat, 200, err.kind, usage, wire_messages, "")
                        raise err
                    _log(scope, tag, attempt, est, lat, 200, "ok", usage, wire_messages,
                         {"text": text, "tool_calls": tool_calls})
                    return LLMResult(text=text, tool_calls=tool_calls, finish_reason=finish, usage=usage,
                                     est_input_tokens=est, latency_s=round(_now() - t_start, 3),
                                     attempts=attempt)
            else:
                failure, retryable, charged = _map_http(status, body)
                if not charged:
                    scope.refund(est)
                _log(scope, tag, attempt, est, lat, status, failure.kind, messages=wire_messages)
        assert failure is not None
        if (retryable and attempt == 1 and scope.can_afford(est)
                and scope.call_timeout() - RETRY_BACKOFF_S >= MIN_CALL_TIMEOUT_S):
            time.sleep(RETRY_BACKOFF_S)
            continue
        failure.logged = True
        raise failure


# ------------------------------------------------------------------------ JSON ----
_FENCE = re.compile(r"```[ \t]*(?:json|JSON)?[ \t]*\r?\n?(.*?)```", re.S)


def _drop_trailing_commas(s: str) -> str:
    out: List[str] = []
    in_str = esc = False
    n = len(s)
    i = 0
    while i < n:
        ch = s[i]
        if in_str:
            out.append(ch)
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
            out.append(ch)
        elif ch == ",":
            k = i + 1
            while k < n and s[k] in " \t\r\n":
                k += 1
            if not (k < n and s[k] in "}]"):
                out.append(ch)
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _balanced_end(s: str, i: int) -> int:
    depth = 0
    in_str = esc = False
    for j in range(i, len(s)):
        ch = s[j]
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
        elif ch == '"':
            in_str = True
        elif ch in "{[":
            depth += 1
        elif ch in "}]":
            depth -= 1
            if depth == 0:
                return j + 1
            if depth < 0:
                return -1
    return -1


def _try_load(s: str, expect: tuple) -> Tuple[bool, Any]:
    for cand in (s, _drop_trailing_commas(s)):
        try:
            v = json.loads(cand)
        except ValueError:
            continue
        if isinstance(v, expect) and not (isinstance(v, bool) and bool not in expect):
            return True, v
    return False, None


def parse_json_loose(text: str, expect: tuple = (dict, list)) -> Any:
    """Parse the JSON value in a model reply.  Tolerates code fences, prose around the value and
    trailing commas.  Raises ValueError when no value of a type in `expect` can be found."""
    if not isinstance(text, str):
        raise ValueError("not text")
    s = text.strip().lstrip("﻿")
    candidates = [s] + [m.group(1).strip() for m in _FENCE.finditer(s)]
    if s.startswith("```"):   # an unclosed fence (reply cut off or sloppy)
        candidates.append(re.sub(r"^```[ \t]*(?:json|JSON)?[ \t]*\r?\n?", "", s).rstrip("`").strip())
    for cand in candidates:
        ok, v = _try_load(cand, expect)
        if ok:
            return v
        tried = 0
        for m in re.finditer(r"[{\[]", cand):
            tried += 1
            if tried > 40:
                break
            end = _balanced_end(cand, m.start())
            if end > 0:
                ok, v = _try_load(cand[m.start():end], expect)
                if ok:
                    return v
    raise ValueError("no JSON value found")


_REASK = ("Your last reply was not valid JSON. Reply again with only the JSON value: "
          "no commentary and no code fences.")


def json_call_ex(messages: Sequence[dict], max_tokens: int = 1024, temperature: float = 0.0, *,
                 json_mode: bool = False, response_format: Optional[dict] = None,
                 expect: tuple = (dict, list), tag: str = "") -> Tuple[Any, List[LLMResult]]:
    """chat() and parse the reply as JSON.  If the reply does not parse, ask once more (the bad
    reply and a short instruction are appended), but only if the scope still has the calls,
    tokens and time for it.  Returns (value, [LLMResult, ...]).  Raises InvalidJSON when no
    parseable reply was obtained.  json_mode=True sends response_format={"type": "json_object"}
    (some providers then require the word JSON in the prompt)."""
    scope = _require_scope()
    rf = response_format or ({"type": "json_object"} if json_mode else None)
    results: List[LLMResult] = []
    msgs = list(messages)
    for ask in (1, 2):
        res = chat(msgs, max_tokens, temperature, response_format=rf, tag=tag)
        results.append(res)
        try:
            return parse_json_loose(res.text, expect), results
        except ValueError:
            pass
        if ask == 2:
            break
        msgs = list(messages) + [{"role": "assistant", "content": res.text},
                                 {"role": "user", "content": _REASK}]
        try:
            est2 = estimate_tokens(msgs, response_format=rf)
        except Exception:  # noqa: BLE001
            break
        if not scope.can_afford(est2):
            raise InvalidJSON("the reply was not valid JSON and the request has no budget left to re-ask",
                              reason="no_budget") from None
    raise InvalidJSON("the reply was not valid JSON, even after one re-ask", reason="still_invalid")


def json_call(messages: Sequence[dict], max_tokens: int = 1024, temperature: float = 0.0, **kw: Any) -> Any:
    """json_call_ex() without the per-call results."""
    return json_call_ex(messages, max_tokens, temperature, **kw)[0]


def tool_call_arguments(tool_call: dict) -> dict:
    """The arguments of one tool call as a dict.  Raises ValueError if they do not parse."""
    fn = tool_call.get("function") if isinstance(tool_call, dict) else None
    raw = fn.get("arguments") if isinstance(fn, dict) else None
    if isinstance(raw, dict):
        return raw
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return {}
    v = parse_json_loose(raw, (dict,))
    return v


# -------------------------------------------------------------------- self test ----
def _selftest() -> int:
    try:
        with request_scope("answer"):
            res = chat([{"role": "user", "content": "Reply with the single word: ok"}],
                       max_tokens=16, temperature=0.0, tag="selftest")
    except LLMError as e:
        print(f"FAIL {e.kind}" + (f" (HTTP {e.status})" if e.status else ""))
        return 1
    except Exception as e:  # noqa: BLE001
        print(f"FAIL {type(e).__name__}")
        return 1
    print(f"OK ({res.est_input_tokens} input tokens estimated, {res.latency_s:.2f}s)")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if "--selftest" in args:
        return _selftest()
    print("usage: python -m engine.llm --selftest")
    return 2


if __name__ == "__main__":
    sys.exit(main())
