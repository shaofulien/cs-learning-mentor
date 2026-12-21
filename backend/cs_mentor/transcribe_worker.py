"""Standalone worker executed inside the faster-whisper Python venv.

Converts arbitrary browser audio (webm/ogg/m4a/wav) via ffmpeg to 16kHz PCM
and transcribes Traditional Chinese + English CS terminology offline.
"""

from __future__ import annotations

import subprocess
import sys
import numpy as np
from faster_whisper import WhisperModel

CS_INITIAL_PROMPT = (
    "以下是繁體中文（台灣用語）與英文夾雜的計算機科學與硬體架構口述解說，"
    "常見專有名詞包含 CoreSight、ATB、ATVALID、ATREADY、AFVALID、AFREADY、"
    "Backpressure、Flush、ATID、Formatter、ETMv4、ETE、TRBE、TMC、ETB、ETF、ETR、"
    "TPIU、Funnel、Replicator、Async Bridge、CTI、CTM、ROM Table、CIDR、PIDR、"
    "LAR、OSLAR、DBGEN、NIDEN、SPIDEN、SPNIDEN、CATU、SMMU、MMU、AXI、AMBA、"
    "TSGEN、STM、STP、Cache、Page Table、TCP、Raft、B-Tree。"
)


def decode_to_float32_16k(path: str) -> np.ndarray:
    proc = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-threads",
            "0",
            "-i",
            path,
            "-f",
            "s16le",
            "-ac",
            "1",
            "-acodec",
            "pcm_s16le",
            "-ar",
            "16000",
            "-",
        ],
        capture_output=True,
        timeout=25,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode("utf-8", errors="replace")[:300])
    return np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0


def main() -> int:
    if len(sys.argv) < 2:
        print("Usage: transcribe_worker.py <audio_file>", file=sys.stderr)
        return 2
    audio = decode_to_float32_16k(sys.argv[1])
    if audio.size == 0:
        return 0
    model = WhisperModel("small", device="cpu", compute_type="int8", cpu_threads=6)
    segments, _ = model.transcribe(
        audio,
        language="zh",
        initial_prompt=CS_INITIAL_PROMPT,
        vad_filter=True,
        beam_size=2,
    )
    text = "".join(seg.text for seg in segments).strip()
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
