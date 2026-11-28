"""Transport to the mock world during /act: plain HTTP, standard library only.

  client = WorldClient(tools_url, mcp_url=None, readonly=False, trace=None)
  client.schemas(apps=None)        OpenAI function-calling schemas (GET tools_url[?apps=a,b])
  client.schema_tokens(apps=None)  estimated input tokens those schemas cost
  client.call(name, args)          POST tools_url/<name> -> ToolResult

This module only moves bytes. It has no prompts, no agent loop and no opinion on which tool
to call or when to write. HTTP errors, tool errors, timeouts and unreachable servers all come
back as ToolResult(ok=False, ...) so an agent can read them; nothing is raised except
WriteBlocked, which is raised before any HTTP when readonly=True and the tool is a write
(or is not a known tool, which cannot be proven to be a read).

Nothing in SPEC.md requires MCP: GET {tools_url} and POST {tools_url}/<tool> cover every tool.
mcp_url is kept on the client for callers that want it; this module never connects to it.
"""
from __future__ import annotations

import copy
import http.client
import json
import re
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple, Union

from . import world_tools

DEFAULT_TIMEOUT_S = 15.0
SUMMARY_CHARS = 200
MAX_RESPONSE_BYTES = 4_000_000
_TOOL_NAME_RE = re.compile(r"^[A-Za-z0-9_]{1,64}$")


def _tokens(text: str) -> int:
    """Same rule as the gateway (harness/common.approx_tokens): ASCII chars // 4, plus one
    per non-ASCII char, minimum 1."""
    ascii_n = sum(1 for ch in text if ord(ch) < 128)
    return max(1, ascii_n // 4 + (len(text) - ascii_n))


class WriteBlocked(Exception):
    """A write (or unknown) tool was called on a readonly client. Nothing was sent."""

    def __init__(self, tool: str):
        super().__init__(f"tool '{tool}' not sent: this client is read-only and '{tool}' is a write "
                         f"(or not a known tool)")
        self.tool = tool


@dataclass
class ToolResult:
    ok: bool
    data: Any = None
    error: Optional[str] = None
    status: int = 0     # HTTP status; 0 means no HTTP response (rejected locally, timeout, unreachable)
    ms: float = 0.0

    def as_dict(self) -> Dict[str, Any]:
        return {"ok": self.ok, "data": self.data, "error": self.error, "status": self.status, "ms": self.ms}

    def summary(self, max_chars: int = SUMMARY_CHARS) -> str:
        """One short line for traces: compact JSON of the data, or the error text."""
        if self.ok:
            try:
                text = json.dumps(self.data, ensure_ascii=False, separators=(",", ":"), default=str)
            except (TypeError, ValueError):
                text = str(self.data)
        else:
            text = f"error: {self.error}"
        return _clip(text, max_chars)


def _clip(text: str, n: int) -> str:
    return text if len(text) <= n else text[: max(0, n - 3)] + "..."


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):  # a redirect becomes an HTTPError the caller sees
        return None


# Direct connections only (no HTTP(S)_PROXY from the environment), no redirects.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def _is_timeout(exc: BaseException) -> bool:
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return True
    reason = getattr(exc, "reason", None)
    return isinstance(reason, (socket.timeout, TimeoutError))


def _apps_key(apps: Union[str, Iterable[str], None]) -> Optional[Tuple[str, ...]]:
    """None = every tool; () = an empty selection; otherwise a sorted tuple of app names."""
    if apps is None:
        return None
    parts = apps.split(",") if isinstance(apps, str) else [str(a) for a in apps]
    names = {p.strip().lower() for p in parts if p.strip()}
    return tuple(sorted(names))


class WorldClient:
    def __init__(self, tools_url: Optional[str], mcp_url: Optional[str] = None, readonly: bool = False,
                 trace: Optional[List[Dict[str, Any]]] = None, timeout: float = DEFAULT_TIMEOUT_S):
        self.tools_url = (tools_url or "").strip().rstrip("/")
        self.mcp_url = mcp_url
        self.readonly = readonly
        self.timeout = timeout
        # Entries are {tool, args, ok, result_summary}; the list is shared with the caller when given.
        self.trace: List[Dict[str, Any]] = trace if trace is not None else []
        self.call_count = 0       # call() invocations that returned a ToolResult (sent or rejected locally)
        self.error_count = 0      # of those, how many came back ok=False
        self.blocked_count = 0    # WriteBlocked raised
        self.total_ms = 0.0       # time spent in tool calls
        self._lock = threading.Lock()
        self._schema_cache: Dict[Optional[Tuple[str, ...]], List[Dict[str, Any]]] = {}

    # ------------------------------------------------------------------ schemas
    def schemas_result(self, apps: Union[str, Iterable[str], None] = None) -> ToolResult:
        """GET tools_url[?apps=a,b]. data is the list of tool schemas. An empty selection
        (e.g. apps=[]) returns [] without any HTTP; apps=None returns all 29."""
        key = _apps_key(apps)
        if key == ():
            return ToolResult(ok=True, data=[])
        with self._lock:
            cached = self._schema_cache.get(key)
        if cached is not None:
            return ToolResult(ok=True, data=copy.deepcopy(cached))
        url = self.tools_url
        if url and key is not None:
            url += "?apps=" + urllib.parse.quote(",".join(key), safe=",")
        res = self._http("GET", url, None, self.timeout)
        if res.ok:
            tools = res.data.get("tools") if isinstance(res.data, dict) else None
            if not isinstance(tools, list):
                return ToolResult(ok=False, error="unexpected schema response (no 'tools' list)",
                                  status=res.status, ms=res.ms)
            with self._lock:
                self._schema_cache[key] = copy.deepcopy(tools)
            res.data = tools
        return res

    def schemas(self, apps: Union[str, Iterable[str], None] = None) -> List[Dict[str, Any]]:
        """The tool schemas, or [] when they could not be fetched (use schemas_result for the reason)."""
        res = self.schemas_result(apps)
        return res.data if res.ok and isinstance(res.data, list) else []

    def schema_tokens(self, apps: Union[str, Iterable[str], None] = None) -> int:
        """Estimated input tokens for these schemas: the gateway's rule applied to their JSON."""
        return _tokens(json.dumps(self.schemas(apps), ensure_ascii=False))

    # -------------------------------------------------------------------- calls
    def call(self, name: str, args: Union[Mapping[str, Any], str, None] = None,
             timeout: Optional[float] = None) -> ToolResult:
        """POST tools_url/<name> with `args` as the JSON body. Never raises except WriteBlocked."""
        name = "" if name is None else str(name)
        if self.readonly and world_tools.is_write(name):
            self._note(name, args if isinstance(args, Mapping) else {}, False, "blocked: read-only client", blocked=True)
            raise WriteBlocked(name)

        t0 = time.monotonic()
        arg_dict, problem = self._prepare(name, args)
        if problem is None:
            body = json.dumps(arg_dict, ensure_ascii=False, allow_nan=False).encode("utf-8")
            res = self._http("POST", f"{self.tools_url}/{urllib.parse.quote(name, safe='')}", body,
                             self.timeout if timeout is None else timeout, tool=name)
        else:
            res = ToolResult(ok=False, error=problem, status=0, ms=round((time.monotonic() - t0) * 1000, 1))
        self._note(name, arg_dict if arg_dict is not None else {}, res.ok, res.summary(), res=res)
        return res

    # ---------------------------------------------------------------- internals
    def _prepare(self, name: str, args: Any) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
        """The argument dict to send, or the reason the call is rejected before any HTTP."""
        if not self.tools_url:
            return None, "no tools_url: the world is not reachable"
        if not _TOOL_NAME_RE.match(name):
            return None, f"invalid tool name {_clip(repr(name), 60)}"
        if args is None:
            args = {}
        if isinstance(args, str):
            try:
                args = json.loads(args) if args.strip() else {}
            except ValueError:
                return None, "arguments must be a JSON object (got text that is not JSON)"
        if not isinstance(args, Mapping):
            return None, "arguments must be a JSON object"
        args = dict(args)
        try:
            json.dumps(args, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as e:
            return None, f"arguments are not JSON-serializable: {e}"
        return args, None

    def _note(self, name: str, args: Mapping[str, Any], ok: bool, summary: str, res: Optional[ToolResult] = None,
              blocked: bool = False) -> None:
        entry = {"tool": name, "args": copy.deepcopy(dict(args)), "ok": ok, "result_summary": summary}
        with self._lock:
            self.trace.append(entry)
            if blocked:
                self.blocked_count += 1
                return
            self.call_count += 1
            if not ok:
                self.error_count += 1
            if res is not None:
                self.total_ms += res.ms

    def _http(self, method: str, url: str, body: Optional[bytes], timeout: float,
              tool: Optional[str] = None) -> ToolResult:
        t0 = time.monotonic()

        def done(ok: bool, data: Any = None, error: Optional[str] = None, status: int = 0) -> ToolResult:
            return ToolResult(ok=ok, data=data, error=error, status=status,
                              ms=round((time.monotonic() - t0) * 1000, 1))

        if not url:
            return done(False, error="no tools_url: the world is not reachable")
        if urllib.parse.urlsplit(url).scheme not in ("http", "https"):
            return done(False, error="tools_url must be http or https")
        req = urllib.request.Request(url, data=body, method=method)
        req.add_header("Accept", "application/json")
        if body is not None:
            req.add_header("Content-Type", "application/json")
        # A timed-out or dropped write may still have been applied; say so rather than guess.
        maybe = " (a write may or may not have been applied)" if tool and world_tools.is_write(tool) else ""
        status, raw = 0, b""
        try:
            with _OPENER.open(req, timeout=timeout) as resp:
                status = resp.status
                raw = resp.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as e:
            status = e.code
            try:
                raw = e.read(MAX_RESPONSE_BYTES + 1)
            except (OSError, http.client.HTTPException):
                raw = b""
            finally:
                e.close()
        except (OSError, http.client.HTTPException, ValueError) as e:
            if _is_timeout(e):
                return done(False, error=f"timed out after {timeout:g}s{maybe}")
            reason = getattr(e, "reason", None) or e
            if isinstance(reason, (ConnectionRefusedError, socket.gaierror)):
                maybe = ""  # the request never reached a server
            return done(False, error=f"could not reach the world: {type(reason).__name__}: {reason}{maybe}")

        if len(raw) > MAX_RESPONSE_BYTES:
            return done(False, error="response too large", status=status)
        text = raw.decode("utf-8", errors="replace")
        try:
            payload = json.loads(text) if text.strip() else None
        except ValueError:
            payload = None
        if 200 <= status < 300:
            if isinstance(payload, dict) and "error" in payload:
                return done(False, error=str(payload["error"]), status=status)
            if isinstance(payload, dict) and ("result" in payload or "tools" in payload):
                return done(True, data=payload["result"] if "result" in payload else payload, status=status)
            return done(False, error=f"unexpected response: {_clip(text, 120)}", status=status)
        if isinstance(payload, dict) and "error" in payload:
            return done(False, error=str(payload["error"]), status=status)
        return done(False, error=f"HTTP {status}: {_clip(text.strip(), 120) or 'no body'}", status=status)
