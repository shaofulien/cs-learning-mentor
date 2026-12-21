"""Server-side offline speech-to-text wrapper using local faster-whisper."""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import tempfile
from pathlib import Path

logger = logging.getLogger("cs_mentor.whisper")

DEFAULT_WHISPER_PYTHON = os.path.expanduser(
    "~/.local/share/line-mausbot-bridge/whisper-venv/bin/python"
)
WORKER_SCRIPT = Path(__file__).resolve().parent / "transcribe_worker.py"
MAX_AUDIO_BYTES = 15 * 1024 * 1024  # 15 MB


def find_whisper_python() -> str | None:
    override = os.environ.get("CS_MENTOR_WHISPER_PYTHON", "").strip()
    if override and Path(override).is_file():
        return override
    if Path(DEFAULT_WHISPER_PYTHON).is_file():
        return DEFAULT_WHISPER_PYTHON
    return None


def whisper_available() -> bool:
    return bool(find_whisper_python() and shutil.which("ffmpeg") and WORKER_SCRIPT.is_file())


async def transcribe_audio_bytes(data: bytes, filename: str = "recording.webm") -> str:
    py_bin = find_whisper_python()
    if not py_bin:
        raise RuntimeError("本機 faster-whisper 環境不可用")
    if not shutil.which("ffmpeg"):
        raise RuntimeError("系統缺少 ffmpeg")
    if not data:
        return ""
    if len(data) > MAX_AUDIO_BYTES:
        raise ValueError("音訊檔案過大（上限 15MB）")

    suffix = Path(filename).suffix or ".webm"
    if len(suffix) > 8 or not suffix.startswith("."):
        suffix = ".webm"

    fd, tmp_path = tempfile.mkstemp(prefix="cs-mentor-stt-", suffix=suffix)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        proc = await asyncio.create_subprocess_exec(
            py_bin,
            str(WORKER_SCRIPT),
            tmp_path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=60)
        except asyncio.TimeoutError:
            proc.kill()
            raise RuntimeError("本機 Whisper 語音轉錄逾時")
        if proc.returncode != 0:
            err = stderr.decode("utf-8", "replace")[:300]
            logger.warning("Whisper failed (rc=%s): %s", proc.returncode, err)
            raise RuntimeError(f"語音轉錄失敗：{err}")
        return stdout.decode("utf-8", "replace").strip()
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
