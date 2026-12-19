# --------------------------------------------------------------------------
# Info      :   HTTP for the ChatGPT engine, from the standard library only.
# Author    :   Ryuji  ryuji@wittyloong.com
# Date      :   2026-11-11
# Guide     :   See the module docstring for its contract and its callers.
# Version   :   0.1 dev
# Changelog :   0.1 first
# --------------------------------------------------------------------------
"""HTTP for the ChatGPT engine, from the standard library only.

The project has no HTTP package, and the system proxy matters: ``urllib`` picks up the proxy settings of the environment
and of the Windows registry (and tunnels HTTPS through a proxy), which a hand-made socket client would not. Blocking calls
run in worker threads so the event loop never waits on the network.

``request`` returns every HTTP status as a ``HttpResponse`` (the caller decides what a 400 means); only a connection that
cannot be made or kept raises. ``stream_lines`` yields the lines of a streamed body (server-sent events) as they arrive and
raises ``WittyHarnessError`` for an HTTP error, with the error body read; ``stream_chunks`` does the same for a body that is not text
(AWS's event stream), as the bytes that arrive. Closing the generator drops the connection at once
(the worker is blocked in a read: the socket is shut down from here), whatever phase the request is in; a connection that
is still being made when the generator is closed is closed unread by the worker when it arrives (``_StreamCall``).
"""

from __future__ import annotations

import asyncio
import contextlib
import http.client
import json
import queue
import socket
import threading
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import AsyncIterator, Mapping
from core.http_response import HttpResponse
from dataclasses import replace
from functools import partial
from typing import Any

from core.provider.inference import (
    CallBegun,
    CallDone,
    Event,
    Finished,
    ItemDone,
    ReasoningDelta,
    ReasoningDone,
    TextDelta,
    TextDone,
)
from core.provider.common.route import ANTHROPIC, Route
from core.provider.common.sse import sse_data
from core.error.base import Sent
from core.harness.errors import WittyHarnessError

USER_AGENT = "WittyCode"
DEFAULT_TIMEOUT = 30.0
STREAM_CONNECT_SECONDS = 20.0
STREAM_IDLE_SECONDS = 120.0
"""A stream that sends nothing (not even a keep-alive) for this long is dead."""
STREAM_QUEUE_LINES = 256
"""Lines that may wait between the worker thread and the consumer. A consumer that stalls holds the worker back: it stops
reading (and so the server stops being drained) instead of buffering the rest of the answer."""
CANCEL_POLL_SECONDS = 0.05
"""How long a worker that is waiting for room in the queue waits before it looks again at the cancelled flag and the loop."""


REFRESH_TERMINAL_CODES = frozenset(
    {
        "invalid_grant",
        "invalid_refresh_token",
        "token_expired",
        "refresh_token_expired",
        "refresh_token_invalidated",
        "refresh_token_reused",
    }
)
USAGE_LIMIT_CODES = frozenset({"subscription_sharing_usage_limit_exceeded"})


_TRANSIENT_CODES = frozenset(
    {
        "network",  # (the connection broke)
        "stream",  # (the answer was cut off)
        "server_error",
        "rate_limit_exceeded",
        "rate_limit_error",
        "overloaded",
        "overloaded_error",
        "api_error",
        "service_unavailable",
        "timeout",
        "throttlingException",
        "ThrottlingException",
        "serviceUnavailableException",
        "ServiceUnavailableException",
        "internalServerException",
        "InternalServerException",
        "modelStreamErrorException",
        "modelTimeoutException",
        "ModelTimeoutException",
        "modelNotReadyException",
    }
)
_PERMANENT_CODES = frozenset(
    {
        "insufficient_quota",
        "billing_not_active",
        "invalid_api_key",
        "context_length_exceeded",
        "ServiceQuotaExceededException",
    }
)


_REFUSED_CODES = frozenset(
    {"invalid_request_error", "insufficient_quota", "invalid_api_key", "context_length_exceeded"}
)


def response_failure(
    message: str,
    *,
    code: str | None = None,
    status: int | None = None,
    request_id: str | None = None,
    retry_after: float | None = None,
) -> WittyHarnessError:
    """Keep the wire code separate from both our numeric code and authorization reasons."""
    if code == "context_length_exceeded":
        reason = "harness.request.context"
    elif status == 429:
        reason = "harness.request.limit"
    elif status in (408, 504):
        reason = "harness.request.timeout"
    elif status is not None and status >= 500:
        reason = "harness.request.unavailable"
    elif status == 403:
        reason = "harness.request.denied"
    elif status is not None and 400 <= status < 500:
        reason = "harness.request.invalid"
    else:
        reason = {
            "invalid_request_error": "harness.request.invalid",
            "insufficient_quota": "harness.request.limit",
            "rate_limit_error": "harness.request.limit",
            "rate_limit_exceeded": "harness.request.limit",
            "429": "harness.request.limit",
            "timeout": "harness.request.timeout",
        }.get(code, "harness.request.failed")
    transient = None
    if code in _PERMANENT_CODES:
        transient = False
    elif code in _TRANSIENT_CODES:
        transient = True
    return WittyHarnessError(
        reason,
        sent="yes",
        refused=code in _REFUSED_CODES,
        transient=transient,
        detail={"status": status},
        provider_code=code,
        request_id=request_id,
        retry_after=retry_after,
        provider_message=message,
    )


def error_from_body(status: int, body: bytes, headers: Mapping[str, str]) -> WittyHarnessError:
    """The error for an HTTP failure. The body is either ``{"error": {"code", "message", "param"}}`` or, before a
    Responses request starts, ``{"detail": "..."}`` (diagnostic text only), or something else entirely."""

    request_id = (
        headers.get("x-request-id")
        or headers.get("openai-request-id")
        or headers.get("x-amzn-requestid")
    )
    text = body.decode("utf-8", "replace").strip()
    parsed: Any = None
    try:
        parsed = json.loads(text) if text else None
    except ValueError:
        parsed = None
    code: str | None = None
    message = ""
    if isinstance(parsed, Mapping):
        error = parsed.get("error")
        if isinstance(error, Mapping):
            code = _text(error.get("code")) or _text(error.get("type")) or None
            message = _text(error.get("message"))
            param = _text(error.get("param"))
            if param:
                message = f"{message} (param: {param})" if message else f"param: {param}"
        elif isinstance(error, str):
            code = error
            message = _text(parsed.get("error_description"))
        if not message:
            message = (
                _text(parsed.get("detail"))
                or _text(parsed.get("message"))
                or _text(parsed.get("Message"))
            )  # (AWS capitalises it at times)
    if code is None and headers.get(
        "x-amzn-errortype"
    ):  # (AWS names the error in a header: "ValidationException:http://...")
        code = headers["x-amzn-errortype"].split(":", 1)[0].strip() or None
    if not message:
        message = text[:300] or f"HTTP {status}"
    wait = headers.get("retry-after-ms")
    seconds: float | None = None
    try:
        seconds = (
            float(wait) / 1000
            if wait
            else (float(headers["retry-after"]) if headers.get("retry-after") else None)
        )
    except ValueError:
        seconds = None  # (a date: not worth parsing, the backoff is as good)
    return response_failure(
        message,
        code=code,
        status=status,
        request_id=request_id,
        retry_after=seconds,
    )


def _text(value: Any) -> str:
    return value if isinstance(value, str) else ""


def _headers_of(message: Any) -> dict[str, str]:
    return {key.lower(): value for key, value in message.items()}


def _prepare(
    method: str,
    url: str,
    headers: Mapping[str, str] | None,
    form: Mapping[str, str] | None,
    json_body: Any,
    body: bytes | None = None,
) -> urllib.request.Request:
    merged = {"User-Agent": USER_AGENT, "Accept": "*/*", **(headers or {})}
    data: bytes | None = None
    if body is not None:  # (bytes already made, e.g. the ones a signature was computed over)
        data = body
    elif form is not None:
        data = urllib.parse.urlencode(form).encode("ascii")
        merged.setdefault("Content-Type", "application/x-www-form-urlencoded")
    elif json_body is not None:
        data = json.dumps(json_body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        merged.setdefault("Content-Type", "application/json")
    return urllib.request.Request(url, data=data, headers=merged, method=method.upper())


def _network_error(error: BaseException, *, sent: Sent) -> WittyHarnessError:
    cause = getattr(error, "reason", None) or error
    if sent == "unknown" and isinstance(cause, (socket.gaierror, ConnectionRefusedError)):
        sent = "no"
    return WittyHarnessError(
        "harness.request.network",
        sent=sent,
        provider_code="network",
        transient=sent == "no",
        detail={"errno": getattr(cause, "errno", None)},
    )


def _socket_of(response: Any) -> Any:
    """The socket under an open response (an ``HTTPError`` wraps the response one level deeper)."""
    try:
        return response.fp.raw._sock
    except AttributeError:
        return response.fp.fp.raw._sock


def _drop_connection(response: Any) -> None:
    """Make a thread that is blocked reading ``response`` return, and drop the connection (the server stops generating).

    Closing the response would wait for the blocked read (it holds the reader's lock), and on Windows ``shutdown`` does not
    wake that read either. urllib has also already "closed" the socket object (only the response's reader keeps the handle
    alive), so ``close()`` on it would do nothing: ``_real_close`` closes the handle itself, which fails the pending read.
    Nothing here waits, so it is safe on the event loop; the closing of the response itself is left to its reader."""
    if response is None:
        return
    with contextlib.suppress(Exception):
        sock = _socket_of(response)
        with contextlib.suppress(OSError):
            sock.shutdown(socket.SHUT_RDWR)
        socket.socket._real_close(sock)


def _abort(response: Any) -> None:
    """Drop the connection and close the response. Only for a thread that is not the one blocked in a read of it."""
    if response is None:
        return
    _drop_connection(response)
    with contextlib.suppress(Exception):
        response.close()


class _StreamConnection:
    """Keep urllib's proxy/TLS behaviour, but switch deadlines immediately after connect, before getresponse()."""

    def __init__(self, *args: Any, call: Any, **kwargs: Any) -> None:
        self.call = call
        super().__init__(*args, **kwargs)
        call._connection = self

    def connect(self) -> None:
        super().connect()
        if self.call.cancelled.is_set():
            self.close()
            raise OSError("stream cancelled")
        self.sock.settimeout(self.call._timeout)

    def send(self, data: Any) -> None:
        if self.sock is None:
            self.connect()
        if self.call.cancelled.is_set():
            self.close()
            raise OSError("stream cancelled")
        # Even a partially sent request may have been accepted: do not blindly replay it.
        self.call._sent = True
        super().send(data)


class _StreamHTTPConnection(_StreamConnection, http.client.HTTPConnection):
    pass


class _StreamHTTPSConnection(_StreamConnection, http.client.HTTPSConnection):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    handler_order = 400

    def http_error_302(
        self, request: Any, response: Any, code: int, message: str, headers: Any
    ) -> Any:
        # A model/OAuth body and arbitrary credential headers must not be forwarded or converted to a GET.
        raise urllib.error.HTTPError(request.full_url, code, message, headers, response)

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


class _StreamHTTPHandler(urllib.request.HTTPHandler):
    handler_order = 400

    def http_open(self, request: Any) -> Any:
        call = getattr(request, "_stream_call", None)
        if call is not None:
            return self.do_open(partial(_StreamHTTPConnection, call=call), request)
        return None


class _StreamHTTPSHandler(urllib.request.HTTPSHandler):
    handler_order = 400

    def https_open(self, request: Any) -> Any:
        call = getattr(request, "_stream_call", None)
        if call is not None:
            return self.do_open(
                partial(_StreamHTTPSConnection, call=call),
                request,
                context=self._context,
                check_hostname=self._check_hostname,
            )
        return None


class _StreamCall:
    """One streamed request: a worker thread reads the response, the async generator that owns the call consumes the lines.

    Cancelling is a state of the call, not an event somebody has to catch: ``cancelled`` stays set for the life of the call
    and the worker looks at it before it connects, the moment it has a response, between lines and while it waits for room
    in the queue. So a response that arrives long after the cancel (a connect can take as long as ``timeout``) is closed
    unread by the worker itself, and there is no helper whose patience could run out first. A cancel also drops a connection
    that is open, which is what wakes a worker that is blocked in a read.

    The worker is a daemon thread and holds nothing the event loop needs: when the loop is gone it cancels itself."""

    def __init__(
        self,
        opener: Any,
        request: urllib.request.Request,
        timeout: float,
        loop: asyncio.AbstractEventLoop,
        wake: asyncio.Event,
        chunk: int = 0,
    ) -> None:
        self._chunk = chunk
        """0: the body is read line by line; otherwise it is read in pieces of at most this many bytes, as they arrive."""
        self._opener = opener
        self._request = request
        self._timeout = timeout
        self._loop = loop
        self._wake = wake
        self._lines: queue.Queue[tuple[str, Any]] = queue.Queue(STREAM_QUEUE_LINES)
        self._lock = threading.Lock()
        self._response: Any = None
        self._connection: Any = None
        self._sent = False
        self._request._stream_call = self
        self.cancelled = threading.Event()

    def start(self) -> threading.Thread:
        thread = threading.Thread(target=self.run, name="wittyharness-stream", daemon=True)
        thread.start()
        return thread

    # ---------------------------------------------------------------- the consumer's side

    def take(self) -> tuple[str, Any]:
        """The next item, or ``queue.Empty``."""
        return self._lines.get_nowait()

    def cancel(self) -> None:
        """Safe to repeat and to call from any thread, at any phase, including after the end."""
        with self._lock:
            self.cancelled.set()
            response = self._response
        _drop_connection(response)
        sock = getattr(self._connection, "sock", None)
        if sock is not None:
            with contextlib.suppress(OSError):
                sock.shutdown(socket.SHUT_RDWR)
            with contextlib.suppress(OSError):
                socket.socket._real_close(sock)
        # (a worker waiting for room gets it at once, sees the flag and goes)
        with contextlib.suppress(queue.Empty):
            while True:
                self._lines.get_nowait()

    # ---------------------------------------------------------------- the worker's side

    def run(self) -> None:
        held: Any = None
        try:
            try:
                if self.cancelled.is_set():
                    return
                held = self._opener.open(
                    self._request, timeout=min(self._timeout, STREAM_CONNECT_SECONDS)
                )
                if not self._adopt(held):
                    return
                with contextlib.suppress(AttributeError, OSError):
                    _socket_of(held).settimeout(self._timeout)
                if self._chunk:
                    while True:
                        data = held.read1(self._chunk)
                        if not data or not self._put("line", data):
                            break
                    if self.cancelled.is_set():
                        return
                else:
                    for raw in held:
                        if not self._put("line", raw.decode("utf-8", "replace").rstrip("\r\n")):
                            return
                _abort(
                    held
                )  # (a consumer that is slow to take the end does not keep the connection)
                self._put("end", None)
            except urllib.error.HTTPError as error:
                held = error
                if self._adopt(error):
                    self._put(
                        "error",
                        error_from_body(error.code, error.read(), _headers_of(error.headers)),
                    )
        except (
            urllib.error.URLError,
            OSError,
            TimeoutError,
            ValueError,
            http.client.HTTPException,
        ) as error:
            if self._sent or held is not None:
                timed_out = isinstance(getattr(error, "reason", error), TimeoutError)
                self._put(
                    "error",
                    WittyHarnessError(
                        "harness.stream.idle" if timed_out else "harness.stream.interrupted",
                        sent="yes" if held is not None else "unknown",
                        provider_code="stream_idle" if timed_out else "stream",
                        transient=False,
                    ),
                )
            else:
                sent: Sent = "no" if self._connection is not None else "unknown"
                self._put("error", _network_error(error, sent=sent))
        except BaseException as error:  # the consumer must not hang on anything
            self._put("error", error)
        finally:
            _abort(held)

    def _adopt(self, response: Any) -> bool:
        """Let a cancel find ``response``. False, with the response dropped, when the call was cancelled before it arrived."""
        with self._lock:
            if not self.cancelled.is_set():
                self._response = response
                return True
        _abort(response)
        return False

    def _put(self, kind: str, value: Any) -> bool:
        """Hand an item to the consumer, waiting for room. False once the call is cancelled (nothing more is wanted)."""
        item = (kind, value)
        while not self.cancelled.is_set():
            try:
                self._lines.put(item, timeout=CANCEL_POLL_SECONDS)
            except queue.Full:
                if self._loop.is_closed():  # (nobody will ever make room)
                    self.cancel()
                continue
            try:
                self._loop.call_soon_threadsafe(self._wake.set)
            except RuntimeError:  # the loop is gone
                self.cancel()
                return False
            return True
        return False


def stream_idle_timeout(request: Mapping[str, Any]) -> float:
    """A bounded patience policy, not a claim about measured service latency. Keep-alives still reset each read."""
    reasoning = request.get("reasoning")
    effort = request.get("wc_reasoning_effort") or (
        reasoning.get("effort") if isinstance(reasoning, Mapping) else None
    )
    return max(
        STREAM_IDLE_SECONDS,
        600.0
        if effort in ("high", "xhigh", "max")
        else 300.0
        if effort == "medium"
        else STREAM_IDLE_SECONDS,
    )


class StreamGroup:
    """Own one account's stream calls, even when several accounts share an HTTP client."""

    def __init__(self) -> None:
        self.closed = False
        self.calls: dict[_StreamCall, asyncio.Event] = {}
        self._lock = threading.Lock()
        self._probes: dict[int, Any] = {}

    @contextlib.contextmanager
    def open_probe(self, opener, request, *, timeout):
        if self.closed:
            raise asyncio.CancelledError
        with opener(request, timeout=timeout) as response:
            with self._lock:
                if self.closed:
                    raise asyncio.CancelledError
                self._probes[id(response)] = response
            try:
                yield response
            finally:
                with self._lock:
                    self._probes.pop(id(response), None)

    def disconnect(self) -> None:
        with self._lock:
            self.closed = True
            for response in self._probes.values():
                _drop_connection(response)
        for call, wake in self.calls.items():
            call.cancel()
            wake.set()
        self.calls.clear()


class HttpClient:
    """Requests with a fixed opener (the default one honours the proxy settings)."""

    def __init__(self, opener: urllib.request.OpenerDirector | None = None) -> None:
        self._opener = opener or urllib.request.build_opener()
        if isinstance(self._opener, urllib.request.OpenerDirector):
            tls = next(
                (h for h in self._opener.handlers if isinstance(h, urllib.request.HTTPSHandler)),
                None,
            )
            self._opener.add_handler(_StreamHTTPHandler())
            self._opener.add_handler(
                _StreamHTTPSHandler(
                    context=getattr(tls, "_context", None),
                    check_hostname=getattr(tls, "_check_hostname", None),
                )
            )
            self._opener.add_handler(_NoRedirect())

    async def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        form: Mapping[str, str] | None = None,
        json_body: Any = None,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> HttpResponse:
        request = await asyncio.to_thread(_prepare, method, url, headers, form, json_body)
        return await asyncio.to_thread(self._send, request, timeout)

    def _send(self, request: urllib.request.Request, timeout: float) -> HttpResponse:
        response = None
        try:
            try:
                response = self._opener.open(request, timeout=timeout)
            except urllib.error.HTTPError as error:
                response = error
            with response:
                return HttpResponse(response.status, _headers_of(response.headers), response.read())
        except (
            urllib.error.URLError,
            OSError,
            TimeoutError,
            ValueError,
            http.client.HTTPException,
        ) as error:
            raise _network_error(error, sent="yes" if response is not None else "unknown") from None

    async def stream_lines(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        json_body: Any = None,
        body: bytes | None = None,
        timeout: float = STREAM_IDLE_SECONDS,
        group: StreamGroup | None = None,
    ) -> AsyncIterator[str]:
        """The lines of the response body, without their line ends. ``timeout`` is how long a read may wait."""
        async with contextlib.aclosing(
            self._stream(method, url, headers, json_body, body, timeout, 0, group)
        ) as stream:
            async for line in stream:
                yield line

    async def stream_chunks(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str] | None = None,
        body: bytes | None = None,
        timeout: float = STREAM_IDLE_SECONDS,
        group: StreamGroup | None = None,
    ) -> AsyncIterator[bytes]:
        """The response body as the pieces of bytes that arrive (at most 64 KiB each)."""
        async with contextlib.aclosing(
            self._stream(method, url, headers, None, body, timeout, 65536, group)
        ) as stream:
            async for piece in stream:
                yield piece

    async def _stream(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str] | None,
        json_body: Any,
        body: bytes | None,
        timeout: float,
        chunk: int,
        group: StreamGroup | None,
    ) -> AsyncIterator[Any]:
        request = await asyncio.to_thread(_prepare, method, url, headers, None, json_body, body)
        wake = asyncio.Event()
        call = _StreamCall(self._opener, request, timeout, asyncio.get_running_loop(), wake, chunk)
        if group is not None:
            if group.closed:
                raise asyncio.CancelledError
            group.calls[call] = wake
        try:
            call.start()
            while True:
                if call.cancelled.is_set():
                    raise asyncio.CancelledError
                try:
                    kind, value = call.take()
                except queue.Empty:
                    # (an item put after the take above has its wake-up queued behind this step, so clearing cannot lose it)
                    wake.clear()
                    await wake.wait()
                    continue
                if kind == "line":
                    yield value
                elif kind == "end":
                    return
                else:
                    raise value
        finally:
            if group is not None:
                group.calls.pop(call, None)
            call.cancel()


def _key_echo_error(status: int | None = None) -> WittyHarnessError:
    return WittyHarnessError(
        "harness.stream.echo", sent="yes", detail={"status": status}, transient=False
    )


class _KeyEchoGuard:
    """Block literal echoes at the output boundary, not protocol words. Not a defense against arbitrary encoding by a server."""

    def __init__(self, key: str) -> None:
        self.key = key
        self.escaped = json.dumps(key)[1:-1]
        self.tails: dict[tuple[type, str], str] = {}

    def literal(self, text: str | None) -> bool:
        return bool(text) and (self.key in text or self.escaped in text)

    def _values(self, value: Any, *, replay_item: bool = False) -> bool:
        if isinstance(value, str):
            return self.literal(value)
        if isinstance(value, dict):
            for field, child in value.items():
                if replay_item:
                    if field in ("type", "role", "status"):  # protocol discriminators, not content
                        continue
                    if field == "arguments" and isinstance(child, str):
                        if self._arguments(child):
                            return True
                        continue
                if self._values(child, replay_item=replay_item):
                    return True
        elif isinstance(value, list):
            return any(self._values(child, replay_item=replay_item) for child in value)
        return False

    def _arguments(self, text: str) -> bool:
        try:
            args = json.loads(text)
        except ValueError:
            return self.literal(
                text
            )  # even an invalid argument string can become a tool diagnostic
        return self._values(args)

    def check(self, event: Event) -> Event:
        if isinstance(event, (TextDelta, ReasoningDelta)):
            channel = (type(event), event.item_id)
            text = self.tails.get(channel, "") + event.text
            if self.key in text or event.item_id == self.key:
                raise _key_echo_error()
            # No buffering latency: only keep a suffix that could still start a cross-fragment match.
            candidate = text.find(self.key[0], max(0, len(text) - len(self.key) + 1))
            if candidate == -1:
                self.tails.pop(channel, None)
            else:
                if channel not in self.tails and len(self.tails) >= 128:
                    raise WittyHarnessError("harness.stream.items", sent="yes", transient=False)
                self.tails[channel] = text[candidate:]
        elif isinstance(event, (TextDone, ReasoningDone)):
            self.tails.pop(
                (TextDelta if isinstance(event, TextDone) else ReasoningDelta, event.item_id), None
            )
            if self.literal(event.text) or event.item_id == self.key:
                raise _key_echo_error()
        elif isinstance(event, (CallBegun, CallDone)):
            if self.literal(event.name) or self.literal(event.call_id) or event.item_id == self.key:
                raise _key_echo_error()
            if isinstance(event, CallDone) and self._arguments(event.arguments):
                raise _key_echo_error()
        elif isinstance(event, ItemDone) and self._values(event.item, replay_item=True):
            raise _key_echo_error()
        elif isinstance(event, Finished):
            # Keep usage and non-reflecting completion details; never put an echo in the request trace.
            return replace(
                event,
                response_id="" if self.literal(event.response_id) else event.response_id,
                incomplete="incomplete" if self.literal(event.incomplete) else event.incomplete,
                diagnostics={} if self._values(event.diagnostics) else event.diagnostics,
            )
        return event


async def _quiet_sse(
    lines: AsyncIterator[str], guard: _KeyEchoGuard, kind: str
) -> AsyncIterator[str]:
    # Wire readers can log malformed packets verbatim. Only an apparent literal in the wire text needs an extra parse;
    # valid JSON is left to the normal reader, regardless of its protocol field names.
    async for data in sse_data(lines):
        if data.strip() == "[DONE]":
            if kind != ANTHROPIC:
                yield "data: [DONE]"
                yield ""
            continue
        if guard.literal(data):
            try:
                valid = isinstance(json.loads(data), dict)
            except ValueError:
                valid = False
            if not valid:
                raise _key_echo_error()
        for line in data.split("\n"):
            yield f"data: {line}"
        yield ""


async def stream_events(
    http: HttpClient,
    protocol,
    route: Route,
    body: dict,
    request: Mapping[str, Any],
    key: str | None,
    *,
    group: StreamGroup | None = None,
) -> AsyncIterator[Event]:
    """Read a routed SSE reply and remove protected credentials before reporting any failure."""
    lines = http.stream_lines(
        "POST",
        route.url,
        headers=route.headers,
        json_body=body,
        timeout=stream_idle_timeout(request),
        group=group,
    )
    guard = _KeyEchoGuard(key) if key else None
    checked = _quiet_sse(lines, guard, route.kind) if guard is not None else None
    try:
        async for event in protocol.read_stream(
            checked if checked is not None else lines, route.origin
        ):
            yield guard.check(event) if guard is not None else event
    except WittyHarnessError as error:
        if guard is not None and any(
            guard.literal(text)
            for text in (error.provider_message, error.provider_code, error.request_id)
        ):
            raise _key_echo_error(error.status) from None
        raise
    except Exception:
        if key:
            raise WittyHarnessError(
                "harness.stream.decode", provider_code="stream", transient=False
            ) from None
        raise
    finally:
        if checked is not None:
            await checked.aclose()
        await lines.aclose()
