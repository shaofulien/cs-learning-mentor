"""Password & HttpOnly Session Cookie authentication with per-IP + global rate limits."""

from __future__ import annotations

import getpass
import hashlib
import hmac
import json
import os
import secrets
import tempfile
import time
from collections import deque
from pathlib import Path
from typing import Any

SESSION_COOKIE = "cs_mentor_session"
SESSION_TTL_SECONDS = 30 * 24 * 3600
MAX_FAILED_PER_IP = 8
MAX_FAILED_GLOBAL = 40
FAILED_WINDOW_SECONDS = 600
MAX_TRACKED_IPS = 2048


def _atomic_write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".auth-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, path)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _hash_password(password: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 240_000).hex()


class AuthManager:
    def __init__(self, data_dir: Path) -> None:
        self.file = data_dir / "auth.json"
        self._failed_ip: dict[str, deque[float]] = {}
        self._failed_global: deque[float] = deque()
        self._data = self._load()

        if self.file.is_file():
            try:
                os.chmod(self.file, 0o600)
            except OSError:
                pass

        env_user = os.environ.get("CS_MENTOR_USERNAME", "").strip()
        if env_user:
            self._data["username"] = env_user
        if not self._data.get("username"):
            try:
                self._data["username"] = getpass.getuser() or "shaofu"
            except Exception:
                self._data["username"] = "shaofu"

        env_pw = os.environ.get("CS_MENTOR_PASSWORD", "").strip()
        if env_pw:
            self._set_password_internal(env_pw, generated=False)
        elif not self._data.get("password_hash"):
            self._set_password_internal(self._generate_password(), generated=True)

    def _load(self) -> dict[str, Any]:
        if self.file.exists():
            try:
                return json.loads(self.file.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {"sessions": {}}

    def _save(self) -> None:
        _atomic_write_json(self.file, self._data)

    @staticmethod
    def _generate_password() -> str:
        alphabet = "abcdefghjkmnpqrstuvwxyz23456789"
        raw = "".join(secrets.choice(alphabet) for _ in range(16))
        return "-".join(raw[i : i + 4] for i in range(0, 16, 4))

    def _set_password_internal(self, password: str, generated: bool) -> None:
        salt = secrets.token_bytes(16)
        self._data["salt"] = salt.hex()
        self._data["password_hash"] = _hash_password(password, salt)
        self._data["generated_password"] = password if generated else None
        self._data["sessions"] = {}
        self._save()

    @property
    def username(self) -> str:
        return str(self._data.get("username") or "shaofu")

    @property
    def generated_password(self) -> str | None:
        return self._data.get("generated_password")

    def verify_password(self, password: str) -> bool:
        salt = bytes.fromhex(self._data["salt"])
        return hmac.compare_digest(
            _hash_password(password, salt), str(self._data["password_hash"])
        )

    def verify_credentials(self, username: str, password: str) -> bool:
        user_ok = hmac.compare_digest(username.strip().lower(), self.username.lower())
        pw_ok = self.verify_password(password)
        return user_ok and pw_ok

    def change_password(
        self, current: str, new: str, new_username: str | None = None
    ) -> bool:
        if not self.verify_password(current):
            return False
        if new_username and new_username.strip():
            self._data["username"] = new_username.strip()
        self._set_password_internal(new, generated=False)
        return True

    # ---------------- rate limiting ----------------
    def _prune_deque(self, q: deque[float], now: float) -> None:
        while q and now - q[0] > FAILED_WINDOW_SECONDS:
            q.popleft()

    def is_rate_limited(self, ip: str) -> bool:
        now = time.time()
        self._prune_deque(self._failed_global, now)
        if len(self._failed_global) >= MAX_FAILED_GLOBAL:
            return True
        q = self._failed_ip.get(ip)
        if q:
            self._prune_deque(q, now)
            if not q:
                self._failed_ip.pop(ip, None)
            elif len(q) >= MAX_FAILED_PER_IP:
                return True
        return False

    def record_failure(self, ip: str) -> None:
        now = time.time()
        self._failed_global.append(now)
        self._prune_deque(self._failed_global, now)
        if len(self._failed_ip) >= MAX_TRACKED_IPS and ip not in self._failed_ip:
            for k in list(self._failed_ip.keys()):
                self._prune_deque(self._failed_ip[k], now)
                if not self._failed_ip[k]:
                    self._failed_ip.pop(k, None)
            if len(self._failed_ip) >= MAX_TRACKED_IPS:
                self._failed_ip.pop(next(iter(self._failed_ip)), None)
        q = self._failed_ip.setdefault(ip, deque())
        q.append(now)

    # ---------------- sessions ----------------
    def create_session(self, user_agent: str = "") -> str:
        sid = secrets.token_urlsafe(32)
        key = hashlib.sha256(sid.encode()).hexdigest()
        now = time.time()
        sessions = self._data.setdefault("sessions", {})
        sessions[key] = {
            "created": now,
            "expires": now + SESSION_TTL_SECONDS,
            "ua": user_agent[:160],
        }
        for k in [k for k, v in sessions.items() if v.get("expires", 0) < now]:
            sessions.pop(k, None)
        self._save()
        return sid

    def validate_session(self, sid: str | None) -> bool:
        if not sid:
            return False
        key = hashlib.sha256(sid.encode()).hexdigest()
        sess = self._data.get("sessions", {}).get(key)
        return bool(sess) and float(sess.get("expires", 0)) > time.time()

    def revoke_session(self, sid: str | None) -> None:
        if not sid:
            return
        key = hashlib.sha256(sid.encode()).hexdigest()
        if self._data.get("sessions", {}).pop(key, None) is not None:
            self._save()
