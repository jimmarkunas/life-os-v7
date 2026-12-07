"""Bounded event handler for subscription-authenticated Codex App Server threads.

Callers pass only events already accepted by their existing dispatch path. This
module does not poll Buzz or start a background service.
"""

from __future__ import annotations

import json
import os
import queue
import subprocess
import tempfile
import threading
import time
from itertools import islice
from pathlib import Path
from typing import Iterable


class OrchestrationError(RuntimeError):
    """A fixed, non-sensitive refusal or runtime failure code."""


class _AppServer:
    MAX_LINE_BYTES = 1_048_576
    MAX_EVENTS_PER_TURN = 10_000
    MAX_OUTPUT_BYTES = 16_384

    def __init__(self, command: list[str], *, timeout: float):
        self.timeout = timeout
        try:
            self.process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                bufsize=0,
            )
        except OSError as exc:
            raise OrchestrationError("app_server_unavailable") from exc
        self._next_id = 0
        self._pending: dict[int, queue.Queue] = {}
        self._pending_lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._notifications: queue.Queue = queue.Queue(maxsize=self.MAX_EVENTS_PER_TURN)
        self._event_count = 0
        self._reader_error: Exception | None = None
        self._reader = threading.Thread(target=self._read_messages, name="codex-app-server-reader", daemon=True)
        self._reader.start()
        self.request(
            "initialize", {"clientInfo": {"name": "lifeos_codex_poc", "title": "LIFE OS Codex POC", "version": "1"}}
        )
        self._send({"method": "initialized", "params": {}})

    def _id(self) -> int:
        with self._pending_lock:
            request_id = self._next_id
            self._next_id += 1
        return request_id

    def _send(self, message: dict) -> None:
        if self.process.poll() is not None or self.process.stdin is None:
            raise OrchestrationError("app_server_exited")
        encoded = (json.dumps(message, separators=(",", ":")) + "\n").encode()
        if len(encoded) > self.MAX_LINE_BYTES:
            raise OrchestrationError("request_too_large")
        try:
            with self._write_lock:
                self.process.stdin.write(encoded)
                self.process.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise OrchestrationError("app_server_write_failed") from exc

    def _read_messages(self) -> None:
        error: Exception = OrchestrationError("app_server_exited")
        try:
            if self.process.stdout is None:
                raise error
            while True:
                line = self.process.stdout.readline(self.MAX_LINE_BYTES + 1)
                if not line:
                    break
                if len(line) > self.MAX_LINE_BYTES or not line.endswith(b"\n"):
                    raise OrchestrationError("invalid_app_server_message")
                try:
                    message = json.loads(line)
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise OrchestrationError("invalid_app_server_message") from exc
                if not isinstance(message, dict):
                    raise OrchestrationError("invalid_app_server_message")
                if "id" in message and "method" not in message:
                    with self._pending_lock:
                        response = self._pending.get(message["id"])
                    if response is not None:
                        response.put(message)
                elif isinstance(message.get("method"), str):
                    self._event_count += 1
                    if self._event_count > self.MAX_EVENTS_PER_TURN:
                        raise OrchestrationError("app_server_event_limit")
                    self._notifications.put_nowait(message)
        except (queue.Full, OSError) as exc:
            error = OrchestrationError("app_server_event_limit")
            error.__cause__ = exc
        except Exception as exc:
            error = exc
        self._reader_error = error
        with self._pending_lock:
            pending = list(self._pending.values())
        for response in pending:
            try:
                response.put_nowait(error)
            except queue.Full:
                pass
        try:
            self._notifications.put_nowait(error)
        except queue.Full:
            pass

    def _receive_response(self, request_id: int) -> dict:
        with self._pending_lock:
            response = self._pending[request_id]
        try:
            message = response.get(timeout=self.timeout)
        except queue.Empty as exc:
            raise OrchestrationError("app_server_timeout") from exc
        finally:
            with self._pending_lock:
                self._pending.pop(request_id, None)
        if isinstance(message, Exception):
            raise message
        if message.get("id") == request_id:
            if "error" in message:
                raise OrchestrationError("app_server_request_failed")
            result = message.get("result")
            if not isinstance(result, dict):
                raise OrchestrationError("invalid_app_server_response")
            return result
        raise OrchestrationError("invalid_app_server_response")

    def request(self, method: str, params: dict | None = None) -> dict:
        request_id = self._id()
        with self._pending_lock:
            if self._reader_error:
                raise self._reader_error
            self._pending[request_id] = queue.Queue(maxsize=1)
        self._send({"method": method, "id": request_id, "params": params or {}})
        return self._receive_response(request_id)

    def completed_turn(self, thread_id: str, turn_id: str) -> dict:
        deadline = time.monotonic() + self.timeout
        output: list[str] = []
        output_size = 0
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise OrchestrationError("app_server_timeout")
            try:
                event = self._notifications.get(timeout=remaining)
            except queue.Empty as exc:
                raise OrchestrationError("app_server_timeout") from exc
            if isinstance(event, Exception):
                raise event
            params = event.get("params", {})
            turn = params.get("turn", {})
            if (
                event.get("method") == "item/agentMessage/delta"
                and params.get("threadId") == thread_id
                and params.get("turnId") == turn_id
            ):
                delta = params.get("delta")
                if not isinstance(delta, str):
                    raise OrchestrationError("invalid_agent_delta")
                output_size += len(delta.encode())
                if output_size > self.MAX_OUTPUT_BYTES:
                    raise OrchestrationError("agent_output_limit")
                output.append(delta)
            if (
                event.get("method") == "turn/completed"
                and params.get("threadId") == thread_id
                and turn.get("id") == turn_id
            ):
                if turn.get("status") != "completed":
                    raise OrchestrationError("turn_not_completed")
                return {**turn, "output": "".join(output)}

    def steer(self, thread_id: str, turn_id: str, text: str) -> None:
        self.request(
            "turn/steer",
            {
                "threadId": thread_id,
                "expectedTurnId": turn_id,
                "input": [{"type": "text", "text": text}],
            },
        )

    def interrupt(self, thread_id: str, turn_id: str) -> None:
        self.request("turn/interrupt", {"threadId": thread_id, "turnId": turn_id})

    def close(self) -> None:
        killed = False
        try:
            if self.process.stdin and not self.process.stdin.closed:
                self.process.stdin.close()
            self.process.wait(timeout=2)
        except (OSError, subprocess.TimeoutExpired):
            killed = True
            self.process.kill()
            self.process.wait()
        finally:
            if self.process.stdout and not self.process.stdout.closed:
                self.process.stdout.close()
            self._reader.join(timeout=1)
        if not killed and self.process.returncode not in (0, None):
            raise OrchestrationError("app_server_exit_nonzero")


class CodexAppServerOrchestrator:
    """Consume accepted events using one bounded, resumable Codex thread."""

    STATE_VERSION = 1
    MAX_EVENT_TEXT = 2_000
    MAX_BATCH_EVENTS = 50

    def __init__(
        self,
        *,
        workspace: str | Path,
        state_path: str | Path,
        command: list[str] | None = None,
        case_id: str = "case-1",
        max_turns: int = 3,
        timeout: float = 120,
    ):
        if not isinstance(max_turns, int) or isinstance(max_turns, bool) or not 1 <= max_turns <= 3:
            raise ValueError("max_turns must be between one and three")
        if not isinstance(timeout, (int, float)) or not 0 < timeout <= 120:
            raise ValueError("timeout must be between zero and 120 seconds")
        self.workspace = Path(workspace).resolve(strict=True)
        if not self.workspace.is_dir():
            raise ValueError("workspace must be a directory")
        if not isinstance(case_id, str) or not case_id or len(case_id) > 100:
            raise ValueError("case_id is required")
        self.case_id = case_id
        self.state_path = Path(state_path)
        self.command = command or ["codex", "app-server"]
        if not self.command or not all(isinstance(part, str) and part for part in self.command):
            raise ValueError("command must be a non-empty argument list")
        self.max_turns = max_turns
        self.timeout = float(timeout)
        self.last_usage: dict = {}
        self._active_lock = threading.Lock()
        self._active: tuple[_AppServer, str, str] | None = None

    @property
    def active_turn(self) -> tuple[str, str] | None:
        with self._active_lock:
            if self._active is None:
                return None
            return self._active[1], self._active[2]

    def steer_current(self, text: str) -> None:
        if not isinstance(text, str) or not text.strip() or len(text) > self.MAX_EVENT_TEXT:
            raise OrchestrationError("invalid_steer_text")
        with self._active_lock:
            active = self._active
        if active is None:
            raise OrchestrationError("no_active_turn")
        active[0].steer(active[1], active[2], text)

    def interrupt_current(self) -> None:
        with self._active_lock:
            active = self._active
        if active is None:
            raise OrchestrationError("no_active_turn")
        active[0].interrupt(active[1], active[2])

    def run(self, events: Iterable[dict], *, live: bool = False) -> list[dict]:
        batch = list(islice(iter(events), self.MAX_BATCH_EVENTS + 1))
        if len(batch) > self.MAX_BATCH_EVENTS:
            raise OrchestrationError("event_batch_limit")
        state = self._load_state()
        results: list[dict] = []
        accepted: list[dict] = []
        seen: set[str] = set()
        for event in batch:
            validated = self._validate_event(event)
            if validated is None:
                results.append(
                    {"event_id": event.get("event_id") if isinstance(event, dict) else None, "status": "ignored"}
                )
                continue
            if state and validated["case"] != state["case_id"]:
                raise OrchestrationError("case_binding_mismatch")
            if state and validated["workspace"] != state["workspace"]:
                raise OrchestrationError("workspace_binding_mismatch")
            if validated["event_id"] in seen or validated["event_id"] in (state or {}).get("completed_events", []):
                results.append({"event_id": validated["event_id"], "status": "duplicate"})
                continue
            if (state or {}).get("pending_event"):
                raise OrchestrationError("ambiguous_turn_pending")
            if len((state or {}).get("completed_events", [])) + len(accepted) >= self.max_turns:
                raise OrchestrationError("turn_cap_reached")
            seen.add(validated["event_id"])
            accepted.append(validated)

        if not accepted:
            return results
        if not live:
            results.extend({"event_id": event["event_id"], "status": "planned"} for event in accepted)
            return results

        server = _AppServer(self.command, timeout=self.timeout)
        try:
            if self._auth_mode(server.request("account/read")) != "chatgpt":
                raise OrchestrationError("subscription_auth_required")
            limits = server.request("account/rateLimits/read")
            if not isinstance(limits.get("rateLimits"), (dict, list)):
                raise OrchestrationError("rate_limits_unavailable")
            usage_before = self._usage_summary(limits)
            self.last_usage = {"auth_mode": "chatgpt", "before": usage_before, "after": None}
            if not state:
                state = {
                    "version": self.STATE_VERSION,
                    "case_id": self.case_id,
                    "workspace": str(self.workspace),
                    "thread_id": None,
                    "completed_events": [],
                    "pending_event": None,
                }
            elif state.get("version") != self.STATE_VERSION or state.get("case_id") != self.case_id:
                raise OrchestrationError("invalid_state")
            if state["thread_id"]:
                thread = server.request(
                    "thread/resume",
                    {
                        "threadId": state["thread_id"],
                        "excludeTurns": True,
                        "cwd": str(self.workspace),
                        "approvalPolicy": "never",
                        "sandbox": "read-only",
                    },
                )
            else:
                thread = server.request(
                    "thread/start",
                    {
                        "cwd": str(self.workspace),
                        "approvalPolicy": "never",
                        "sandbox": "read-only",
                        "serviceName": "lifeos_codex_poc",
                    },
                )
            thread_id = thread.get("thread", {}).get("id")
            if (
                not isinstance(thread_id, str)
                or not thread_id
                or thread.get("thread", {}).get("modelProvider") not in (None, "openai")
            ):
                raise OrchestrationError("invalid_thread")
            state["thread_id"] = thread_id
            self._save_state(state)

            for event in accepted:
                state["pending_event"] = event["event_id"]
                self._save_state(state)
                started = server.request(
                    "turn/start",
                    {
                        "threadId": thread_id,
                        "cwd": str(self.workspace),
                        "approvalPolicy": "never",
                        "input": [{"type": "text", "text": event["text"]}],
                    },
                )
                turn_id = started.get("turn", {}).get("id")
                if not isinstance(turn_id, str) or not turn_id:
                    raise OrchestrationError("invalid_turn")
                with self._active_lock:
                    self._active = (server, thread_id, turn_id)
                try:
                    completed = server.completed_turn(thread_id, turn_id)
                except OrchestrationError as error:
                    if str(error) == "turn_not_completed":
                        # The turn definitely ended (interrupted or failed): the case stays usable.
                        state["pending_event"] = None
                        self._save_state(state)
                    raise
                finally:
                    with self._active_lock:
                        self._active = None
                state["completed_events"].append(event["event_id"])
                state["pending_event"] = None
                self._save_state(state)
                results.append(
                    {
                        "event_id": event["event_id"],
                        "status": "completed",
                        "thread_id": thread_id,
                        "turn_id": turn_id,
                        "output": completed["output"],
                    }
                )
            after = server.request("account/rateLimits/read")
            if not isinstance(after.get("rateLimits"), (dict, list)):
                raise OrchestrationError("rate_limits_unavailable")
            self.last_usage["after"] = self._usage_summary(after)
            return results
        finally:
            server.close()

    def _validate_event(self, event: dict) -> dict | None:
        if not isinstance(event, dict):
            raise OrchestrationError("invalid_event")
        if event.get("accepted") is not True:
            return None
        event_id = event.get("event_id")
        case_id = event.get("case")
        text = event.get("text")
        workspace = event.get("workspace")
        if not isinstance(event_id, str) or not event_id or len(event_id) > 200:
            raise OrchestrationError("invalid_event_id")
        if case_id != self.case_id:
            raise OrchestrationError("case_mismatch")
        if not isinstance(workspace, str):
            raise OrchestrationError("workspace_mismatch")
        try:
            resolved_workspace = str(Path(workspace).resolve(strict=True))
        except OSError as exc:
            raise OrchestrationError("workspace_mismatch") from exc
        if resolved_workspace != str(self.workspace):
            raise OrchestrationError("workspace_mismatch")
        if not isinstance(text, str) or not text.strip() or len(text) > self.MAX_EVENT_TEXT:
            raise OrchestrationError("invalid_event_text")
        return {"event_id": event_id, "case": case_id, "workspace": resolved_workspace, "text": text}

    @staticmethod
    def _auth_mode(response: dict) -> str | None:
        """The login type the App Server reports: the account type, else the legacy authMode field."""
        account = response.get("account")
        if isinstance(account, dict):
            mode = account.get("type")
        else:
            mode = response.get("authMode")
        return mode if isinstance(mode, str) else None

    @staticmethod
    def _usage_summary(response: dict) -> dict:
        limits = response["rateLimits"]
        if isinstance(limits, list):
            rows = limits
        else:
            rows = [limits]
        safe_rows = []
        for limit in rows:
            if not isinstance(limit, dict):
                continue
            safe = {"limit_id": limit.get("limitId")}
            for name in ("primary", "secondary"):
                window = limit.get(name)
                if isinstance(window, dict):
                    safe[name] = {
                        key: window[key]
                        for key in ("usedPercent", "windowDurationMins")
                        if isinstance(window.get(key), (int, float))
                    }
            if isinstance(limit.get("rateLimitReachedType"), str):
                safe["reached"] = limit["rateLimitReachedType"]
            safe_rows.append(safe)
        credits = response.get("rateLimitResetCredits")
        summary = {"limits": safe_rows}
        if isinstance(credits, dict) and isinstance(credits.get("availableCount"), int):
            summary["reset_credits_available"] = credits["availableCount"]
        return summary

    def _load_state(self) -> dict | None:
        if self.state_path.is_symlink():
            raise OrchestrationError("unsafe_state_path")
        if not self.state_path.exists():
            return None
        if self.state_path.stat().st_mode & 0o077:
            raise OrchestrationError("unsafe_state_permissions")
        try:
            state = json.loads(self.state_path.read_text())
        except (OSError, json.JSONDecodeError) as exc:
            raise OrchestrationError("invalid_state") from exc
        if not isinstance(state, dict) or state.get("version") != self.STATE_VERSION:
            raise OrchestrationError("invalid_state")
        return state

    def _save_state(self, state: dict) -> None:
        self.state_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.state_path.parent.stat().st_mode & 0o077:
            raise OrchestrationError("unsafe_state_directory_permissions")
        if self.state_path.is_symlink():
            raise OrchestrationError("unsafe_state_path")
        data = json.dumps(state, sort_keys=True, separators=(",", ":")).encode()
        fd, temporary = tempfile.mkstemp(prefix=".codex-state-", dir=self.state_path.parent)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.state_path)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
