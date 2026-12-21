"""CLI entrypoint for CS Learning Mentor OS."""

from __future__ import annotations

import argparse
import logging
import subprocess
import sys
from pathlib import Path

import uvicorn

from .server import DEFAULT_COURSES_DIR, DEFAULT_DATA_DIR, create_app


def _detect_tailscale_ip() -> str | None:
    try:
        out = subprocess.check_output(
            ["tailscale", "ip", "-4"], text=True, stderr=subprocess.DEVNULL, timeout=3
        ).strip()
        return out.splitlines()[0] if out else None
    except Exception:
        return None


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="CS Learning Mentor OS server")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8780, help="Bind port (default 8780)")
    parser.add_argument(
        "--tailscale",
        action="store_true",
        help="Bind to 0.0.0.0 and display Tailscale URL (still behind Auth + firewall)",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=DEFAULT_DATA_DIR,
        help="Data directory for SQLite DB and auth state",
    )
    parser.add_argument(
        "--courses-dir",
        type=Path,
        default=DEFAULT_COURSES_DIR,
        help="Directory containing built-in YAML course packs",
    )
    parser.add_argument("--log-level", default="info")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    )

    host = "0.0.0.0" if args.tailscale and args.host == "127.0.0.1" else args.host
    app = create_app(data_dir=args.data_dir, courses_dir=args.courses_dir)
    auth = app.state.auth

    print("=" * 64, file=sys.stderr)
    print("  CS Learning Mentor OS", file=sys.stderr)
    print(f"  Local URL : http://127.0.0.1:{args.port}", file=sys.stderr)
    if args.tailscale:
        ts_ip = _detect_tailscale_ip()
        if ts_ip:
            print(f"  Tailscale : http://{ts_ip}:{args.port}", file=sys.stderr)
    print(f"  Username  : {auth.username}", file=sys.stderr)
    if auth.generated_password:
        print(f"  Init Pass : {auth.generated_password}", file=sys.stderr)
    print("=" * 64, file=sys.stderr)

    uvicorn.run(
        app,
        host=host,
        port=args.port,
        log_level=args.log_level.lower(),
        proxy_headers=True,
        forwarded_allow_ips="127.0.0.1,::1",
    )
