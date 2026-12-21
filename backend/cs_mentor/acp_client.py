"""Hardened sandboxed Agent Client Protocol (ACP) client for `agy acp`.

Security invariants (NON-NEGOTIABLE for public-facing web exposure):
  1. Always spawns `agy acp --sandbox --include-default-customizations=false`
     inside an empty dedicated directory (`data/acp_empty_sandbox/`).
  2. NEVER passes `--add-dir` and NEVER passes `--dangerously-skip-permissions`.
  3. Declares `clientCapabilities` with fs/terminal ALL disabled.
  4. Unconditionally REJECTS every `session/request_permission` request from
     the agent (a learning mentor requires zero tool/file/shell access).
  5. Treats all model output strictly as untrusted text/JSON.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
from pathlib import Path
from typing import Any, Awaitable, Callable

logger = logging.getLogger("cs_mentor.acp")

DeltaCallback = Callable[[str, str], Awaitable[None]]  # (kind: 'text'|'thought', chunk)


class AcpError(RuntimeError):
    def __init__(self, message: str, code: int | None = None, data: Any = None):
        super().__init__(message)
        self.code = code
        self.data = data


def find_agy_binary() -> str:
    override = os.environ.get("AGY_BIN")
    if override:
        return override
    found = shutil.which("agy")
    if found:
        return found
    fallback = os.path.expanduser("~/.local/bin/agy")
    if os.path.exists(fallback):
        return fallback
    raise AcpError(
        "找不到 agy 指令。請確認已安裝 Antigravity CLI，或設定 AGY_BIN 環境變數。"
    )


def build_deny_permission_response(params: dict[str, Any]) -> dict[str, Any]:
    """Unconditionally deny any tool/permission request from ACP."""
    raw_options = params.get("options") or []
    reject_always = None
    reject_any = None
    for opt in raw_options:
        if not isinstance(opt, dict):
            continue
        opt_id = opt.get("optionId")
        kind = str(opt.get("kind") or "").lower()
        if opt_id is None:
            continue
        if kind.startswith("reject") and "always" in kind:
            reject_always = str(opt_id)
            break
        if kind.startswith("reject") and reject_any is None:
            reject_any = str(opt_id)

    chosen = reject_always or reject_any
    if chosen:
        return {"outcome": {"outcome": "selected", "optionId": chosen}}
    return {"outcome": {"outcome": "cancelled"}}


class SandboxedAcpWorker:
    """Owns one locked-down `agy acp --sandbox` subprocess for pure text reasoning."""

    def __init__(
        self,
        *,
        sandbox_dir: Path,
        label: str = "mentor",
    ) -> None:
        self.sandbox_dir = sandbox_dir
        self.label = label
        self.proc: asyncio.subprocess.Process | None = None
        self.init_result: dict[str, Any] = {}
        self.denied_permission_count: int = 0

        self._next_id = 0
        self._pending: dict[int, asyncio.Future[Any]] = {}
        self._write_lock = asyncio.Lock()
        self._turn_lock = asyncio.Lock()
        self._reader_task: asyncio.Task[None] | None = None
        self._stderr_task: asyncio.Task[None] | None = None
        self._stderr_tail: list[str] = []
        self._closed = True

        # Active prompt streaming sink
        self._active_session_id: str | None = None
        self._active_cb: DeltaCallback | None = None
        self._active_text_parts: list[str] = []
        self._active_thought_parts: list[str] = []
        self._last_activity: float = 0.0

    @property
    def alive(self) -> bool:
        return (
            self.proc is not None
            and self.proc.returncode is None
            and not self._closed
        )

    def _prepare_empty_sandbox(self) -> None:
        self.sandbox_dir.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.sandbox_dir, 0o700)
        except OSError:
            pass
        # Keep sandbox strictly empty
        for entry in self.sandbox_dir.iterdir():
            try:
                if entry.is_dir() and not entry.is_symlink():
                    shutil.rmtree(entry, ignore_errors=True)
                else:
                    entry.unlink(missing_ok=True)
            except OSError:
                pass

    async def ensure_started(self) -> None:
        if self.alive:
            return
        await self.start()

    async def start(self) -> dict[str, Any]:
        await self.close()
        self._prepare_empty_sandbox()
        self._closed = False
        self._stderr_tail.clear()

        args = [
            find_agy_binary(),
            "acp",
            "--sandbox",
            "--include-default-customizations=false",
        ]
        logger.info("[%s] spawning hardened ACP: %s (cwd=%s)", self.label, " ".join(args), self.sandbox_dir)
        self.proc = await asyncio.create_subprocess_exec(
            *args,
            cwd=str(self.sandbox_dir),
            env=os.environ.copy(),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            limit=1 << 26,
        )
        self._reader_task = asyncio.create_task(self._read_stdout())
        self._stderr_task = asyncio.create_task(self._read_stderr())
        self.init_result = await self._request(
            "initialize",
            {
                "protocolVersion": 1,
                "clientCapabilities": {
                    "fs": {"readTextFile": False, "writeTextFile": False},
                    "terminal": False,
                },
            },
            timeout=60,
        )
        return self.init_result

    async def close(self) -> None:
        self._closed = True
        self._fail_pending(AcpError("ACP 連線已關閉"))
        proc = self.proc
        self.proc = None
        if proc and proc.returncode is None:
            try:
                if proc.stdin:
                    proc.stdin.close()
            except Exception:
                pass
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=5)
            except (asyncio.TimeoutError, ProcessLookupError):
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass
            except Exception:
                pass
        for task in (self._reader_task, self._stderr_task):
            if task and not task.done():
                task.cancel()
        self._reader_task = None
        self._stderr_task = None

    async def run_prompt(
        self,
        *,
        prompt_text: str,
        model: str,
        on_delta: DeltaCallback | None = None,
        idle_timeout_sec: float = 90.0,
        max_timeout_sec: float = 240.0,
    ) -> tuple[str, str]:
        """Run a fresh isolated ACP session for one bounded turn.

        Because SQLite is the single source of truth, using a fresh session per
        turn guarantees zero unbounded context bloat and zero cross-topic bleed.
        Automatically self-heals and retries once with a fresh sandboxed worker
        if the ACP subprocess encounters a transient startup/session error
        before emitting any text output.
        Returns (assistant_text, thoughts_text).
        """
        async with self._turn_lock:
            for attempt in range(2):
                try:
                    return await self._run_prompt_once(
                        prompt_text=prompt_text,
                        model=model,
                        on_delta=on_delta,
                        idle_timeout_sec=idle_timeout_sec,
                        max_timeout_sec=max_timeout_sec,
                    )
                except (AcpError, BrokenPipeError, ConnectionResetError, EOFError) as exc:
                    emitted_text = bool(self._active_text_parts)
                    is_timeout = "逾時" in str(exc)
                    if attempt == 0 and not emitted_text and not is_timeout:
                        logger.warning(
                            "[%s] transient ACP error before output (%s); restarting sandbox worker and retrying once",
                            self.label,
                            exc,
                        )
                        await self.close()
                        await asyncio.sleep(0.6)
                        continue
                    raise
            raise AcpError("ACP 重試後仍無法完成請求")

    async def _run_prompt_once(
        self,
        *,
        prompt_text: str,
        model: str,
        on_delta: DeltaCallback | None = None,
        idle_timeout_sec: float = 90.0,
        max_timeout_sec: float = 240.0,
    ) -> tuple[str, str]:
        await self.ensure_started()
        # Always keep sandbox clean between runs
        self._prepare_empty_sandbox()

        self._active_text_parts = []
        self._active_thought_parts = []

        sess_res = await self._request(
            "session/new",
            {"cwd": str(self.sandbox_dir), "mcpServers": []},
            timeout=90,
        )
        session_id = str(sess_res["sessionId"])

        if model:
            try:
                await self._request(
                    "session/set_model",
                    {"sessionId": session_id, "modelId": model},
                    timeout=30,
                )
            except AcpError as exc:
                logger.warning("[%s] set_model(%s) failed: %s", self.label, model, exc)

        self._active_session_id = session_id
        self._active_cb = on_delta
        loop = asyncio.get_running_loop()
        self._last_activity = loop.time()

        req_task = asyncio.create_task(
            self._request(
                "session/prompt",
                {
                    "sessionId": session_id,
                    "prompt": [{"type": "text", "text": prompt_text}],
                },
            )
        )
        started_at = loop.time()
        try:
            while not req_task.done():
                done, _ = await asyncio.wait({req_task}, timeout=1.0)
                if done:
                    break
                now = loop.time()
                if now - self._last_activity > idle_timeout_sec:
                    req_task.cancel()
                    await self.close()
                    raise AcpError(f"模型回應逾時（超過 {int(idle_timeout_sec)} 秒無輸出）")
                if now - started_at > max_timeout_sec:
                    req_task.cancel()
                    await self.close()
                    raise AcpError(f"單回合逾時（超過 {int(max_timeout_sec)} 秒）")
            await req_task
            return (
                "".join(self._active_text_parts).strip(),
                "".join(self._active_thought_parts).strip(),
            )
        finally:
            self._active_session_id = None
            self._active_cb = None

    # ---------------- JSON-RPC plumbing ----------------
    async def _send(self, obj: dict[str, Any]) -> None:
        if not self.alive or not self.proc or not self.proc.stdin:
            raise AcpError("agy acp 程序未執行" + self._stderr_hint())
        payload = (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8")
        async with self._write_lock:
            self.proc.stdin.write(payload)
            await self.proc.stdin.drain()

    async def _request(
        self, method: str, params: dict[str, Any], timeout: float | None = None
    ) -> Any:
        self._next_id += 1
        req_id = self._next_id
        fut: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._pending[req_id] = fut
        try:
            await self._send(
                {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params}
            )
            if timeout:
                return await asyncio.wait_for(fut, timeout)
            return await fut
        finally:
            self._pending.pop(req_id, None)

    def _stderr_hint(self) -> str:
        if not self._stderr_tail:
            return ""
        return " | " + " ; ".join(self._stderr_tail[-3:])

    def _fail_pending(self, exc: BaseException) -> None:
        for fut in list(self._pending.values()):
            if not fut.done():
                fut.set_exception(exc)
        self._pending.clear()

    async def _read_stderr(self) -> None:
        assert self.proc and self.proc.stderr
        while True:
            line = await self.proc.stderr.readline()
            if not line:
                return
            text = line.decode("utf-8", "replace").rstrip()
            if text:
                self._stderr_tail.append(text[:300])
                self._stderr_tail = self._stderr_tail[-20:]
                logger.debug("[%s] stderr: %s", self.label, text)

    async def _read_stdout(self) -> None:
        assert self.proc and self.proc.stdout
        try:
            while True:
                line = await self.proc.stdout.readline()
                if not line:
                    break
                try:
                    msg = json.loads(line)
                except json.JSONDecodeError:
                    continue
                await self._dispatch(msg)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("[%s] stdout reader crashed", self.label)
        finally:
            if not self._closed:
                self._closed = True
                self._fail_pending(AcpError("agy acp 意外結束" + self._stderr_hint()))

    async def _dispatch(self, msg: dict[str, Any]) -> None:
        method = msg.get("method")
        has_id = "id" in msg

        if method is None and has_id:
            fut = self._pending.get(msg["id"])
            if fut is None or fut.done():
                return
            if msg.get("error") is not None:
                err = msg["error"]
                fut.set_exception(
                    AcpError(
                        str(err.get("message") if isinstance(err, dict) else err),
                        code=err.get("code") if isinstance(err, dict) else None,
                    )
                )
            else:
                fut.set_result(msg.get("result"))
            return

        params = msg.get("params") or {}

        # Agent -> Client request: STRICTLY DENY ALL PERMISSIONS
        if method is not None and has_id:
            asyncio.create_task(self._handle_agent_request(msg["id"], method, params))
            return

        # Agent -> Client notification
        if method == "session/update":
            await self._handle_session_update(params)

    async def _handle_agent_request(
        self, req_id: Any, method: str, params: dict[str, Any]
    ) -> None:
        try:
            if method == "session/request_permission":
                self.denied_permission_count += 1
                tool_name = (params.get("toolCall") or {}).get("name") or "unknown"
                logger.warning(
                    "[%s] SECURITY: auto-denied ACP permission request for tool=%s (total=%d)",
                    self.label,
                    tool_name,
                    self.denied_permission_count,
                )
                result = build_deny_permission_response(params)
                await self._send({"jsonrpc": "2.0", "id": req_id, "result": result})
                return
            await self._send(
                {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Method denied in mentor sandbox: {method}"},
                }
            )
        except Exception:
            logger.exception("[%s] failed answering agent request", self.label)

    async def _handle_session_update(self, params: dict[str, Any]) -> None:
        if not self._active_session_id:
            return
        notif_sid = str(params.get("sessionId") or "")
        if notif_sid and notif_sid != self._active_session_id:
            return
        self._last_activity = asyncio.get_running_loop().time()
        update = params.get("update") or {}
        kind = update.get("sessionUpdate")
        if kind in ("agent_message_chunk", "agent_thought_chunk"):
            content = update.get("content") or {}
            text = content.get("text", "") if isinstance(content, dict) else ""
            if not text:
                return
            if kind == "agent_message_chunk":
                self._active_text_parts.append(text)
                if self._active_cb:
                    await self._active_cb("text", text)
            else:
                self._active_thought_parts.append(text)
                if self._active_cb:
                    await self._active_cb("thought", text)


async def list_agy_models(timeout: float = 25.0) -> list[dict[str, str]]:
    """Run `agy models` and parse `<id>\\t<name>` lines."""
    proc = await asyncio.create_subprocess_exec(
        find_agy_binary(),
        "models",
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except asyncio.TimeoutError:
        proc.kill()
        raise AcpError("讀取 agy models 逾時")
    models: list[dict[str, str]] = []
    for raw in out.decode("utf-8", "replace").splitlines():
        if "\t" not in raw:
            continue
        model_id, name = raw.split("\t", 1)
        model_id, name = model_id.strip(), name.strip()
        if model_id and " " not in model_id:
            models.append({"id": model_id, "name": name or model_id})
    return models
