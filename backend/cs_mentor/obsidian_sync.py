"""Two-way live sync bridge between CS Learning Mentor OS and Shaodian Obsidian Vault.

Design invariants & safety boundaries:
  * All filesystem I/O happens strictly inside vetted backend Python code —
    `agy acp` workers remain 100% sandboxed (empty cwd, deny_all permissions).
  * Every read/write is strictly confined under `<vault_root>/CS-Mentor/` with
    canonical path-traversal checks; dot-prefixed files/dirs (`.shaodian/`,
    `.trash/`) and `attachments/` are NEVER touched.
  * Atomic writes use a non-dot, non-`.md` sibling temp file (`csmentor_*.tmp`)
    plus `fsync` and `os.replace()` so Shaodian's live `rglob("*.md")` scanner
    never observes partial writes or triggers cross-device EXDEV errors.
  * Zero HTML comment pollution: notes use pure human-readable YAML frontmatter,
    Callouts, Collapsible Toggles, `[[WikiLinks]]`, and clean H2 section markers
    (`## 白話講解`, `## 費曼白話筆記`, `## 參考來源筆記本`) that round-trip cleanly
    through Shaodian's Notion-style block editor.
  * Unmanaged extra sections authored by the learner in Shaodian are preserved.
"""

from __future__ import annotations

import logging
import os
import re
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from .storage import MentorStorage, _derive_note_title, _new_id
from .srs import iso_utc, utc_now

logger = logging.getLogger("cs_mentor.obsidian_sync")

TAIPEI_TZ = timezone(timedelta(hours=8))

DEFAULT_OBSIDIAN_VAULT_DIR = Path(
    "/home/shaofu/.gemini/antigravity/scratch/obsidian-web/data/vault"
)
DEFAULT_SHAODIAN_BASE_URL = "https://shaobot.duckdns.org/shaodian"
DEFAULT_MENTOR_BASE_URL = "https://shao-mentor.duckdns.org"
MANAGED_NAMESPACE = "CS-Mentor"
TOPIC_MOC_FILENAME = "00-主題總覽.md"

EXPLAIN_HEADING = "白話講解"
FEYNMAN_HEADING = "費曼白話筆記"
SOURCES_HEADING = "參考來源筆記本"

EXPLAIN_PLACEHOLDER = "尚未生成白話講解，請在 CS Mentor 點擊「開始白話講解」，或直接在此開始撰寫。"
FEYNMAN_PLACEHOLDER = "尚無費曼白話筆記。可在此新增 `### 筆記標題` 並用自己的話寫下因果理解，將自動同步回 CS Mentor。"

_FORBIDDEN_NAME_RE = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_MULTI_SPACE_RE = re.compile(r"\s+")
_FENCE_RE = re.compile(r"^\s*(`{3,}|~{3,})")
_H2_RE = re.compile(r"^\s{0,3}##\s+(.+?)\s*#*\s*$")
_H3_RE = re.compile(r"^\s{0,3}###\s+(.+?)\s*#*\s*$")
_HR_RE = re.compile(r"^\s{0,3}(?:---|\*\*\*|___)\s*$")
_NUM_PREFIX_RE = re.compile(r"^\d+\.\s+")

STAGE_ZH: dict[str, str] = {
    "unread": "未讀",
    "read": "已講解",
    "understood": "已理解",
    "explained": "費曼通關",
    "applied": "實戰應用",
    "mastered": "獨立掌握",
}


def sanitize_filename_segment(
    raw: str,
    *,
    fallback: str = "未命名",
    max_len: int = 64,
    max_bytes: int = 165,
) -> str:
    """Clean a topic or unit title into a safe, human-readable Obsidian path segment."""
    text = str(raw or "").strip()
    # Preserve readability for common technical separators before stripping forbidden chars
    text = text.replace(": ", "：").replace(":", "：").replace("/", "・").replace("\\", "・")
    text = _FORBIDDEN_NAME_RE.sub(" ", text)
    text = _MULTI_SPACE_RE.sub(" ", text).strip(" ._-")
    if not text:
        text = fallback
    if len(text) > max_len:
        text = text[:max_len].rstrip(" ._-") or fallback
    # Enforce UTF-8 byte cap so Linux NAME_MAX (255 bytes) is never exceeded with prefixes/.md
    while len(text.encode("utf-8")) > max_bytes and len(text) > 1:
        text = text[:-1].rstrip(" ._-")
    if not text:
        text = fallback
    # Never allow dot-prefixed segments
    if text.startswith("."):
        text = "note_" + text.lstrip(".")
    return text


def _tag_slug(raw: str, max_len: int = 42) -> str:
    """Produce a clean Obsidian tag segment (no spaces or special punctuation)."""
    cleaned = re.sub(r"[^\w\u4e00-\u9fff\-]+", "-", str(raw or "").strip())
    cleaned = re.sub(r"-{2,}", "-", cleaned).strip("-_")
    return cleaned[:max_len] or "topic"


def _yaml_quote(value: str) -> str:
    escaped = str(value or "").replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")
    return f'"{escaped}"'


def _taipei_iso_now() -> str:
    return datetime.now(TAIPEI_TZ).isoformat(timespec="seconds")


def _strip_edge_dividers(text: str) -> str:
    """Trim leading/trailing blank lines and section divider lines (`---`)."""
    lines = text.splitlines()
    while lines and (not lines[0].strip() or _HR_RE.match(lines[0])):
        lines.pop(0)
    while lines and (not lines[-1].strip() or _HR_RE.match(lines[-1])):
        lines.pop()
    return "\n".join(lines).strip()


def _sanitize_explain_body_for_embed(markdown: str) -> str:
    """Prevent accidental collision with top-level managed H2 section headings inside explain body."""
    if not markdown.strip():
        return ""
    out: list[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    for line in markdown.splitlines():
        fm = _FENCE_RE.match(line)
        if fm:
            marker = fm.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len:
                in_fence = False
            out.append(line)
            continue
        if not in_fence:
            m = _H2_RE.match(line)
            if m and m.group(1).strip() in (EXPLAIN_HEADING, FEYNMAN_HEADING, SOURCES_HEADING):
                out.append(f"### {m.group(1).strip()}")
                continue
        out.append(line)
    return "\n".join(out).strip()


def _normalize_compare_text(text: str) -> str:
    return "\n".join(ln.rstrip() for ln in (text or "").replace("\r\n", "\n").splitlines()).strip()


def _is_explain_placeholder(text: str) -> bool:
    norm = _normalize_compare_text(text)
    if not norm:
        return True
    if norm == EXPLAIN_PLACEHOLDER:
        return True
    stripped = re.sub(r"^>\s*", "", norm).strip()
    return stripped == EXPLAIN_PLACEHOLDER


def _is_feynman_placeholder(text: str) -> bool:
    norm = _normalize_compare_text(text)
    if not norm:
        return True
    if norm == FEYNMAN_PLACEHOLDER:
        return True
    stripped = re.sub(r"^>\s*", "", norm).strip()
    return stripped == FEYNMAN_PLACEHOLDER


def parse_feynman_section(
    section_text: str,
    existing_notes: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Parse `## 費曼白話筆記` section into structured multi-note entries.

    Accepts any `### Title` headings (with or without leading numbering like `1. `).
    Preserves existing note IDs and timestamps when titles match; gracefully adopts
    freeform text without headings as a single note so nothing typed in Shaodian is lost.
    """
    body = _strip_edge_dividers(section_text)
    if _is_feynman_placeholder(body):
        return []

    raw_entries: list[tuple[str, str]] = []
    preamble_lines: list[str] = []
    cur_title: str | None = None
    cur_lines: list[str] = []

    in_fence = False
    fence_char = ""
    fence_len = 0

    for line in body.splitlines():
        fm = _FENCE_RE.match(line)
        if fm:
            marker = fm.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len:
                in_fence = False
            if cur_title is not None:
                cur_lines.append(line)
            else:
                preamble_lines.append(line)
            continue

        if not in_fence:
            hm = _H3_RE.match(line)
            if hm:
                if cur_title is not None:
                    raw_entries.append((cur_title, "\n".join(cur_lines).strip()))
                raw_heading = hm.group(1).strip()
                # Strip legacy auto-numbering if present (`1. Title` -> `Title`)
                clean_heading = _NUM_PREFIX_RE.sub("", raw_heading).strip() or raw_heading
                cur_title = clean_heading
                cur_lines = []
                continue

        if cur_title is not None:
            cur_lines.append(line)
        else:
            preamble_lines.append(line)

    if cur_title is not None:
        raw_entries.append((cur_title, "\n".join(cur_lines).strip()))

    preamble = "\n".join(preamble_lines).strip()
    if preamble and not _is_feynman_placeholder(preamble):
        raw_entries.insert(0, (_derive_note_title("", preamble, 1), preamble))

    # Match against existing SQLite notes to preserve stable IDs and timestamps
    existing_list = list(existing_notes or [])
    used_existing_ids: set[str] = set()
    by_title: dict[str, list[dict[str, Any]]] = {}
    for ex in existing_list:
        t_key = str(ex.get("title") or "").strip().lower()
        by_title.setdefault(t_key, []).append(ex)

    now_iso = iso_utc(utc_now())
    parsed: list[dict[str, Any]] = []
    for idx, (title, content) in enumerate(raw_entries, start=1):
        norm_title = _derive_note_title(title, content, idx)
        if _is_feynman_placeholder(content) and norm_title == FEYNMAN_PLACEHOLDER[: len(norm_title)]:
            continue
        matched: dict[str, Any] | None = None
        for cand in by_title.get(norm_title.lower(), []):
            cid = str(cand.get("id") or "")
            if cid and cid not in used_existing_ids:
                matched = cand
                used_existing_ids.add(cid)
                break
        if matched is None and idx - 1 < len(existing_list):
            # Fallback match by content equality if user renamed a heading
            norm_c = _normalize_compare_text(content)
            for cand in existing_list:
                cid = str(cand.get("id") or "")
                if cid and cid not in used_existing_ids and norm_c and _normalize_compare_text(str(cand.get("content") or "")) == norm_c:
                    matched = cand
                    used_existing_ids.add(cid)
                    break

        if matched is not None:
            unchanged = (
                str(matched.get("title") or "").strip() == norm_title
                and _normalize_compare_text(str(matched.get("content") or "")) == _normalize_compare_text(content)
            )
            parsed.append(
                {
                    "id": str(matched["id"]),
                    "title": norm_title,
                    "content": content,
                    "created_at": str(matched.get("created_at") or now_iso),
                    "updated_at": str(matched.get("updated_at") or now_iso) if unchanged else now_iso,
                }
            )
        else:
            parsed.append(
                {
                    "id": _new_id("fnote"),
                    "title": norm_title,
                    "content": content,
                    "created_at": now_iso,
                    "updated_at": now_iso,
                }
            )

    return parsed


def parse_unit_markdown(
    markdown_text: str,
    existing_notes: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Extract explain article, multi-entry Feynman notes, and unmanaged extra sections."""
    text = (markdown_text or "").replace("\r\n", "\n")
    lines = text.splitlines()

    # Locate top-level managed H2 section boundaries (respecting fenced code blocks)
    markers: list[tuple[int, str]] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    # Skip YAML frontmatter if present
    start_idx = 0
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].strip() == "---":
                start_idx = i + 1
                break

    managed_names = {EXPLAIN_HEADING, FEYNMAN_HEADING, SOURCES_HEADING}
    all_h2: list[tuple[int, str]] = []

    for i in range(start_idx, len(lines)):
        line = lines[i]
        fm = _FENCE_RE.match(line)
        if fm:
            marker = fm.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_len:
                in_fence = False
            continue
        if in_fence:
            continue
        hm = _H2_RE.match(line)
        if hm:
            heading_name = hm.group(1).strip()
            all_h2.append((i, heading_name))
            if heading_name in managed_names:
                markers.append((i, heading_name))

    def _slice_managed(target_name: str) -> tuple[bool, str]:
        for idx, (line_no, name) in enumerate(markers):
            if name != target_name:
                continue
            end_line = len(lines)
            if target_name == SOURCES_HEADING:
                # Sources section ends at the next H2 of ANY name (preserving user trailing sections)
                for h_line, _ in all_h2:
                    if h_line > line_no:
                        end_line = h_line
                        break
            else:
                if idx + 1 < len(markers):
                    end_line = markers[idx + 1][0]
            chunk = "\n".join(lines[line_no + 1 : end_line])
            return True, chunk
        return False, ""

    has_explain, raw_explain = _slice_managed(EXPLAIN_HEADING)
    has_feynman, raw_feynman = _slice_managed(FEYNMAN_HEADING)

    explain_body = _strip_edge_dividers(raw_explain) if has_explain else ""
    if _is_explain_placeholder(explain_body):
        explain_body = ""

    feynman_notes = (
        parse_feynman_section(raw_feynman, existing_notes=existing_notes)
        if has_feynman
        else list(existing_notes or [])
    )

    # Capture any custom user sections appended after `## 參考來源筆記本`
    extra_tail = ""
    sources_pos = next((ln for ln, name in markers if name == SOURCES_HEADING), None)
    if sources_pos is not None:
        next_custom_h2 = next((ln for ln, _ in all_h2 if ln > sources_pos), None)
        if next_custom_h2 is not None:
            extra_tail = "\n".join(lines[next_custom_h2:]).strip()

    return {
        "has_explain": has_explain,
        "has_feynman": has_feynman,
        "explain_article": explain_body,
        "feynman_notes": feynman_notes,
        "extra_tail": extra_tail,
    }


def wikilink_for_note(note_path: str, alias: str) -> str:
    """Build an unambiguous Obsidian `[[path|alias]]` wikilink without `.md` extension."""
    target = note_path[:-3] if note_path.endswith(".md") else note_path
    clean_alias = str(alias or "").replace("|", "｜").replace("]", "）").replace("[", "（").strip()
    return f"[[{target}|{clean_alias}]]" if clean_alias else f"[[{target}]]"


class ObsidianSyncBridge:
    """Managed two-way sync between CS Mentor SQLite and Shaodian Vault (`CS-Mentor/`)."""

    def __init__(
        self,
        storage: MentorStorage,
        *,
        vault_dir: Path | None = None,
        shaodian_base_url: str | None = None,
        mentor_base_url: str | None = None,
    ) -> None:
        self.storage = storage
        env_vault = os.environ.get("CS_MENTOR_OBSIDIAN_VAULT_DIR")
        if vault_dir is not None:
            self.vault_root: Path | None = Path(vault_dir)
        elif env_vault is not None:
            cleaned = env_vault.strip()
            self.vault_root = (
                None if cleaned.lower() in ("", "0", "none", "false", "off") else Path(cleaned)
            )
        else:
            self.vault_root = DEFAULT_OBSIDIAN_VAULT_DIR

        self.shaodian_base_url = (
            shaodian_base_url
            or os.environ.get("CS_MENTOR_SHAODIAN_URL")
            or DEFAULT_SHAODIAN_BASE_URL
        ).rstrip("/")
        self.mentor_base_url = (
            mentor_base_url
            or os.environ.get("CS_MENTOR_PUBLIC_URL")
            or DEFAULT_MENTOR_BASE_URL
        ).rstrip("/")

    @property
    def enabled(self) -> bool:
        return self.vault_root is not None and self.vault_root.is_dir()

    @property
    def managed_root(self) -> Path:
        if self.vault_root is None:
            raise RuntimeError("Obsidian Vault 未設定")
        return (self.vault_root / MANAGED_NAMESPACE).resolve()

    def _resolve_managed_path(self, rel_path: str) -> Path:
        """Strictly resolve a vault-relative path and enforce confinement under `CS-Mentor/`."""
        if not self.enabled:
            raise RuntimeError("Shaodian Vault 目錄不存在或未啟用")
        norm = str(rel_path or "").replace("\\", "/").lstrip("/")
        if not norm or ".." in Path(norm).parts:
            raise ValueError(f"不合法的筆記路徑：{rel_path}")
        parts = Path(norm).parts
        if parts[0] != MANAGED_NAMESPACE:
            raise ValueError(f"路徑必須位於 {MANAGED_NAMESPACE}/ 目錄內：{rel_path}")
        if any(p.startswith(".") for p in parts):
            raise ValueError(f"禁止存取隱藏路徑：{rel_path}")
        resolved_root = self.managed_root
        target = (self.vault_root.resolve() / norm).resolve()  # type: ignore[union-attr]
        if not target.is_relative_to(resolved_root):
            raise ValueError(f"路徑越界拒絕存取：{rel_path}")
        return target

    def _atomic_write_text(self, target: Path, content: str) -> int:
        """Write UTF-8 text atomically using a non-dot, non-`.md` sibling temp file."""
        target.parent.mkdir(parents=True, exist_ok=True)
        # Re-verify confinement after mkdir
        if not target.resolve().is_relative_to(self.managed_root):
            raise ValueError(f"拒絕寫入受控目錄之外：{target}")
        fd, tmp_name = tempfile.mkstemp(
            dir=str(target.parent), prefix="csmentor_", suffix=".tmp"
        )
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(content)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, target)
            return target.stat().st_mtime_ns
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass
            raise

    def _safe_remove_stale_file(self, rel_path: str, topic_folder_rel: str) -> bool:
        """Delete a superseded managed `.md` file strictly inside the topic folder and prune empty dirs."""
        if not self.enabled or not rel_path or not rel_path.endswith(".md"):
            return False
        try:
            target = self._resolve_managed_path(rel_path)
            topic_root = self._resolve_managed_path(topic_folder_rel)
        except ValueError:
            return False
        if not target.is_relative_to(topic_root) or target == topic_root:
            return False
        if target.name == TOPIC_MOC_FILENAME:
            return False
        if not target.is_file():
            return False
        try:
            target.unlink()
            self._prune_empty_dirs(target.parent, stop_at=topic_root)
            return True
        except OSError as exc:
            logger.warning("Failed removing stale note %s: %s", target, exc)
            return False

    def _prune_empty_dirs(self, start_dir: Path, *, stop_at: Path) -> None:
        """Remove strictly empty subdirectories up to (but never including) `stop_at`."""
        try:
            cur = start_dir.resolve()
            boundary = stop_at.resolve()
            managed = self.managed_root
        except Exception:
            return
        while cur != boundary and cur.is_relative_to(boundary) and cur.is_relative_to(managed):
            try:
                if any(cur.iterdir()):
                    break
                cur.rmdir()
            except OSError:
                break
            cur = cur.parent

    # ---------------- Deep Links ----------------

    def build_note_url(self, rel_path: str, *, heading: str = "") -> str:
        qs = f"note={quote(rel_path, safe='/')}"
        if heading:
            qs += f"&heading={quote(heading, safe='')}"
        return f"{self.shaodian_base_url}/?{qs}"

    def build_graph_url(self) -> str:
        return f"{self.shaodian_base_url}/?view=graph"

    def build_tag_url(self, tag: str) -> str:
        clean = tag if tag.startswith("#") else f"#{tag}"
        return f"{self.shaodian_base_url}/?q={quote(clean, safe='')}"

    def build_mentor_unit_url(self, topic_id: str, concept_id: str | None = None) -> str:
        if concept_id:
            return f"{self.mentor_base_url}/?topic={quote(topic_id)}&unit={quote(concept_id)}"
        return f"{self.mentor_base_url}/?topic={quote(topic_id)}"

    # ---------------- Hierarchical Tree Path Allocation ----------------

    def ensure_topic_folder(self, topic: dict[str, Any]) -> str:
        """Return stable folder name inside `CS-Mentor/` for a topic."""
        existing = str(topic.get("obsidian_folder") or "").strip()
        if existing and "/" not in existing and "\\" not in existing and not existing.startswith("."):
            return existing
        base = sanitize_filename_segment(
            topic.get("title") or topic.get("slug") or topic["id"],
            max_len=64,
            max_bytes=165,
        )
        used = {
            str(t.get("obsidian_folder") or "")
            for t in self.storage.list_topics()
            if t["id"] != topic["id"]
        }
        cand = base
        if cand in used:
            cand = f"{base} ({str(topic['id'])[-4:]})"
        self.storage.set_topic_obsidian_folder(topic["id"], cand)
        return cand

    def compute_topic_note_paths(
        self,
        topic: dict[str, Any],
        all_concepts: list[dict[str, Any]] | None = None,
    ) -> dict[str, str]:
        """Compute recursive folder-nested vault-relative `.md` paths mirroring the unit tree.

        * Branch units (units that have children, at any depth L0/L1/L2/...) get a dedicated
          ordered folder `<parent>/<NN>-<title>/`, with the unit's own note pinned at the top
          as `<parent>/<NN>-<title>/00-<title>.md` and children nested beneath it recursively.
        * Leaf units (no children) are placed directly as `<parent>/<NN>-<title>.md`.
        """
        folder = self.ensure_topic_folder(topic)
        root_dir = f"{MANAGED_NAMESPACE}/{folder}"
        concepts_list = (
            list(all_concepts)
            if all_concepts is not None
            else self.storage.list_concepts(topic["id"])
        )
        if not concepts_list:
            return {}

        known_ids = {str(c["id"]) for c in concepts_list}
        children_by_parent: dict[str | None, list[dict[str, Any]]] = {}
        for c in concepts_list:
            cid = str(c["id"])
            raw_pid = c.get("parent_concept_id")
            pid = str(raw_pid) if (raw_pid and str(raw_pid) in known_ids and str(raw_pid) != cid) else None
            children_by_parent.setdefault(pid, []).append(c)

        paths: dict[str, str] = {}
        visited: set[str] = set()

        def _assign(parent_id: str | None, parent_dir: str, depth: int) -> None:
            siblings = children_by_parent.get(parent_id) or []
            if not siblings:
                return
            pad = 3 if len(siblings) >= 100 else 2
            # Gently shorten deep segment names if tree becomes very deep so PATH_MAX is respected
            seg_max_len = 60 if depth < 5 else (44 if depth < 10 else 32)
            seg_max_bytes = 155 if depth < 5 else (110 if depth < 10 else 80)
            used_names: set[str] = set()

            for idx, c in enumerate(siblings, start=1):
                cid = str(c["id"])
                if cid in visited:
                    continue
                visited.add(cid)

                raw_seg = sanitize_filename_segment(
                    c.get("title") or c.get("slug") or cid,
                    max_len=seg_max_len,
                    max_bytes=seg_max_bytes,
                )
                numbered = f"{idx:0{pad}d}-{raw_seg}"
                cand = numbered
                if cand.lower() in used_names or cand == TOPIC_MOC_FILENAME[:-3]:
                    cand = f"{numbered} ({cid[-4:]})"
                used_names.add(cand.lower())

                sub_children = [
                    ch for ch in (children_by_parent.get(cid) or []) if str(ch["id"]) not in visited
                ]
                if sub_children:
                    unit_dir = f"{parent_dir}/{cand}"
                    self_stem = f"00-{raw_seg}"
                    if self_stem == TOPIC_MOC_FILENAME[:-3]:
                        self_stem = f"00-{raw_seg} ({cid[-4:]})"
                    paths[cid] = f"{unit_dir}/{self_stem}.md"
                    _assign(cid, unit_dir, depth + 1)
                else:
                    paths[cid] = f"{parent_dir}/{cand}.md"

        _assign(None, root_dir, 0)

        # Safety fallback for any disconnected cycle nodes
        for c in concepts_list:
            cid = str(c["id"])
            if cid not in paths:
                raw_seg = sanitize_filename_segment(
                    c.get("title") or c.get("slug") or cid, max_len=60, max_bytes=155
                )
                paths[cid] = f"{root_dir}/{raw_seg} ({cid[-4:]}).md"

        return paths

    def _recorded_managed_path(self, concept: dict[str, Any]) -> str:
        raw = str(concept.get("obsidian_note_path") or "").strip()
        if raw and raw.startswith(f"{MANAGED_NAMESPACE}/") and raw.endswith(".md"):
            return raw
        return ""

    def ensure_concept_note_path(
        self,
        topic: dict[str, Any],
        concept: dict[str, Any],
        all_concepts: list[dict[str, Any]] | None = None,
        *,
        prefer_existing_on_disk: bool = False,
    ) -> str:
        """Return vault-relative `.md` path for a learning unit.

        When `prefer_existing_on_disk=True`, returns the currently recorded path if that
        file still exists on disk (e.g. before a tree relocation has been flushed).
        Otherwise returns the canonical nested folder path computed from the current unit tree.
        """
        recorded = self._recorded_managed_path(concept)
        if prefer_existing_on_disk and recorded and self.enabled:
            try:
                if self._resolve_managed_path(recorded).is_file():
                    return recorded
            except ValueError:
                pass

        path_map = self.compute_topic_note_paths(topic, all_concepts=all_concepts)
        desired = path_map.get(str(concept["id"]))
        if not desired:
            folder = self.ensure_topic_folder(topic)
            seg = sanitize_filename_segment(
                concept.get("title") or concept.get("slug") or concept["id"],
                max_len=60,
                max_bytes=155,
            )
            desired = f"{MANAGED_NAMESPACE}/{folder}/{seg}.md"
        if not recorded:
            self.storage.set_concept_obsidian_meta(concept["id"], note_path=desired)
        return desired

    def topic_moc_rel_path(self, topic: dict[str, Any]) -> str:
        folder = self.ensure_topic_folder(topic)
        return f"{MANAGED_NAMESPACE}/{folder}/{TOPIC_MOC_FILENAME}"

    def get_topic_links(self, topic: dict[str, Any]) -> dict[str, Any]:
        folder = self.ensure_topic_folder(topic)
        moc_path = f"{MANAGED_NAMESPACE}/{folder}/{TOPIC_MOC_FILENAME}"
        moc_exists = False
        if self.enabled:
            try:
                moc_exists = self._resolve_managed_path(moc_path).is_file()
            except Exception:
                moc_exists = False
        topic_tag = f"CS-Mentor/{_tag_slug(topic.get('slug') or topic.get('title') or topic['id'])}"
        return {
            "enabled": self.enabled,
            "folder": f"{MANAGED_NAMESPACE}/{folder}",
            "moc_path": moc_path,
            "moc_exists": moc_exists,
            "moc_url": self.build_note_url(moc_path),
            "graph_url": self.build_graph_url(),
            "tag_url": self.build_tag_url(topic_tag),
        }

    def get_concept_links(
        self,
        topic: dict[str, Any],
        concept: dict[str, Any],
        all_concepts: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        note_path = self.ensure_concept_note_path(
            topic,
            concept,
            all_concepts=all_concepts,
            prefer_existing_on_disk=True,
        )
        moc_path = self.topic_moc_rel_path(topic)
        file_exists = False
        if self.enabled:
            try:
                file_exists = self._resolve_managed_path(note_path).is_file()
            except Exception:
                file_exists = False
        return {
            "enabled": self.enabled,
            "note_path": note_path,
            "file_exists": file_exists,
            "note_url": self.build_note_url(note_path),
            "explain_url": self.build_note_url(note_path, heading=EXPLAIN_HEADING),
            "feynman_url": self.build_note_url(note_path, heading=FEYNMAN_HEADING),
            "moc_url": self.build_note_url(moc_path),
            "graph_url": self.build_graph_url(),
        }

    # ---------------- Markdown Rendering ----------------

    def render_unit_markdown(
        self,
        *,
        topic: dict[str, Any],
        concept: dict[str, Any],
        all_concepts: list[dict[str, Any]],
        sources: list[dict[str, Any]],
        extra_tail: str = "",
        path_by_id: dict[str, str] | None = None,
    ) -> str:
        """Render the complete integrated Shaodian Markdown note for a learning unit."""
        by_id = {c["id"]: c for c in all_concepts}
        resolved_paths = (
            dict(path_by_id)
            if path_by_id is not None
            else self.compute_topic_note_paths(topic, all_concepts=all_concepts)
        )

        moc_path = self.topic_moc_rel_path(topic)
        topic_tag = f"CS-Mentor/{_tag_slug(topic.get('slug') or topic.get('title') or topic['id'])}"
        stage = str(concept.get("stage") or "unread")
        stage_zh = STAGE_ZH.get(stage, stage)
        depth = int(concept.get("depth") or 0)

        # Parent, children, prev/next links in tree traversal order
        parent_id = concept.get("parent_concept_id")
        parent = by_id.get(parent_id) if parent_id else None
        children = [c for c in all_concepts if c.get("parent_concept_id") == concept["id"]]
        idx_in_tree = next((i for i, c in enumerate(all_concepts) if c["id"] == concept["id"]), -1)
        prev_unit = all_concepts[idx_in_tree - 1] if idx_in_tree > 0 else None
        next_unit = (
            all_concepts[idx_in_tree + 1]
            if 0 <= idx_in_tree < len(all_concepts) - 1
            else None
        )

        lines: list[str] = [
            "---",
            "type: cs-mentor-unit",
            f"topic: {_yaml_quote(topic['title'])}",
            f"topic_id: {topic['id']}",
            f"unit_id: {concept['id']}",
            f"depth: {depth}",
            f"stage: {stage}",
            f"difficulty: {concept.get('difficulty', 'beginner')}",
            "aliases:",
            f"  - {_yaml_quote(concept['title'])}",
            "tags:",
            "  - CS-Mentor",
            f"  - {topic_tag}",
            f"  - stage/{stage}",
            f"updated: {_yaml_quote(_taipei_iso_now())}",
            "---",
            "",
            f"# {concept['title']}",
            "",
            "> [!INFO] 單元導航與雙向連結",
            f"> - **主題總覽**：{wikilink_for_note(moc_path, topic['title'])}",
        ]

        if parent and parent["id"] in resolved_paths:
            lines.append(
                f"> - **上層母單元**：{wikilink_for_note(resolved_paths[parent['id']], parent['title'])}"
            )
        if children:
            child_links = "、".join(
                wikilink_for_note(resolved_paths[ch["id"]], ch["title"])
                for ch in children
                if ch["id"] in resolved_paths
            )
            if child_links:
                lines.append(f"> - **下層子單元 ({len(children)})**：{child_links}")

        nav_bits: list[str] = []
        if prev_unit and prev_unit["id"] in resolved_paths:
            nav_bits.append(
                f"上一單元 {wikilink_for_note(resolved_paths[prev_unit['id']], prev_unit['title'])}"
            )
        if next_unit and next_unit["id"] in resolved_paths:
            nav_bits.append(
                f"下一單元 {wikilink_for_note(resolved_paths[next_unit['id']], next_unit['title'])}"
            )
        if nav_bits:
            lines.append(f"> - **學習脈絡**：{' ｜ '.join(nav_bits)}")

        lines.append(
            f"> - **掌握狀態**：`{stage_zh} ({stage})` ｜ **難度**：`{concept.get('difficulty', 'beginner')}` ｜ **層級**：`L{depth}`"
        )
        lines.append(
            f"> - **CS Mentor 互動練習**：[回到 CS Mentor 進行費曼學習]({self.build_mentor_unit_url(topic['id'], concept['id'])})"
        )

        # Collapsible 4-part Unit Blueprint Toggle
        blueprint_lines: list[str] = []
        if str(concept.get("summary") or "").strip():
            blueprint_lines.append(f"- **15 分鐘範圍與目標**：{str(concept['summary']).strip()}")
        if concept.get("core_mechanisms"):
            blueprint_lines.append("- **核心骨幹模組**：")
            for m in concept["core_mechanisms"]:
                blueprint_lines.append(f"  - {m}")
        if concept.get("scope_exclusions"):
            blueprint_lines.append("- **刻意不教的邊界**：")
            for x in concept["scope_exclusions"]:
                blueprint_lines.append(f"  - {x}")
        if concept.get("context_links"):
            blueprint_lines.append("- **前置與上下文關聯**：")
            for x in concept["context_links"]:
                blueprint_lines.append(f"  - {x}")
        if concept.get("common_misconceptions"):
            blueprint_lines.append("- **常見誤區警戒**：")
            for m in concept["common_misconceptions"]:
                blueprint_lines.append(f"  - {m}")
        if str(concept.get("reference_hint") or "").strip():
            blueprint_lines.append(f"- **權威文件對照**：{str(concept['reference_hint']).strip()}")

        if blueprint_lines:
            lines.append("")
            lines.append("> [!NOTE]- 單元規格書（15 分鐘範圍、骨幹與邊界）")
            for bl in blueprint_lines:
                lines.append(f"> {bl}")

        # Section 1: Fixed Explain Article
        explain_body = _sanitize_explain_body_for_embed(str(concept.get("explain_article") or ""))
        lines.extend(
            [
                "",
                "---",
                "",
                f"## {EXPLAIN_HEADING}",
                "",
                explain_body if explain_body else f"> {EXPLAIN_PLACEHOLDER}",
            ]
        )

        # Section 2: Multi-entry Feynman Notes
        notes = list(concept.get("feynman_notes") or [])
        lines.extend(
            [
                "",
                "---",
                "",
                f"## {FEYNMAN_HEADING}",
                "",
            ]
        )
        if not notes:
            lines.append(f"> {FEYNMAN_PLACEHOLDER}")
        else:
            for idx, n in enumerate(notes, start=1):
                title = str(n.get("title") or f"費曼筆記 {idx}").strip().replace("\n", " ")
                body = str(n.get("content") or "").strip()
                lines.append(f"### {title}")
                if body:
                    lines.append("")
                    lines.append(body)
                if idx < len(notes):
                    lines.append("")

        # Section 3: Sources
        ready_sources = [s for s in sources if s.get("status") == "ready" and s.get("enabled", True)]
        lines.extend(
            [
                "",
                "---",
                "",
                f"## {SOURCES_HEADING}",
                "",
            ]
        )
        if not ready_sources:
            lines.append("- 目前尚未收錄外部來源。")
        else:
            for s in ready_sources:
                lbl = s.get("label") or f"S{s.get('seq', 1)}"
                title = str(s.get("title") or s.get("domain") or "來源").replace("[", "（").replace("]", "）")
                url = str(s.get("url") or "").strip()
                domain = str(s.get("domain") or "").strip()
                if url:
                    dom_part = f"（`{domain}`）" if domain else ""
                    lines.append(f"- `[{lbl}]` [{title}]({url}){dom_part}")
                else:
                    lines.append(f"- `[{lbl}]` {title}")

        # Preserve any learner-authored trailing sections verbatim
        if extra_tail.strip():
            lines.extend(["", "---", "", extra_tail.strip()])

        return "\n".join(lines).rstrip() + "\n"

    def render_topic_moc_markdown(
        self,
        *,
        topic: dict[str, Any],
        all_concepts: list[dict[str, Any]],
        path_by_id: dict[str, str] | None = None,
    ) -> str:
        """Render a Map-of-Content hub note linking every learning unit in the topic."""
        resolved_paths = (
            dict(path_by_id)
            if path_by_id is not None
            else self.compute_topic_note_paths(topic, all_concepts=all_concepts)
        )
        topic_tag = f"CS-Mentor/{_tag_slug(topic.get('slug') or topic.get('title') or topic['id'])}"
        total = len(all_concepts)
        explained_cnt = sum(1 for c in all_concepts if str(c.get("explain_article") or "").strip())
        passed_cnt = sum(
            1 for c in all_concepts if c.get("stage") in ("explained", "applied", "mastered")
        )
        notes_cnt = sum(len(c.get("feynman_notes") or []) for c in all_concepts)

        lines: list[str] = [
            "---",
            "type: cs-mentor-topic",
            f"topic: {_yaml_quote(topic['title'])}",
            f"topic_id: {topic['id']}",
            f"domain: {_yaml_quote(topic.get('domain', ''))}",
            f"difficulty: {topic.get('difficulty', 'beginner')}",
            "tags:",
            "  - CS-Mentor",
            f"  - {topic_tag}",
            "  - CS-Mentor/MOC",
            f"updated: {_yaml_quote(_taipei_iso_now())}",
            "---",
            "",
            f"# {topic['title']}",
            "",
            "> [!INFO] 主題學習總覽（MOC）",
            f"> - **領域**：{topic.get('domain', '')} ｜ **難度**：`{topic.get('difficulty', 'beginner')}`",
            f"> - **學習進度**：共 `{total}` 個學習單元 ｜ 已有白話講解 `{explained_cnt}` 篇 ｜ 費曼通關 `{passed_cnt}` 個 ｜ 費曼筆記 `{notes_cnt}` 則",
            f"> - **在 CS Mentor 開啟**：[前往 CS Mentor 主題總覽]({self.build_mentor_unit_url(topic['id'])})",
        ]

        if str(topic.get("description") or "").strip():
            lines.extend(["", str(topic["description"]).strip()])

        lines.extend(["", "## 學習單元知識樹", ""])
        for c in all_concepts:
            note_path = resolved_paths.get(str(c["id"])) or self.ensure_concept_note_path(
                topic, c, all_concepts=all_concepts
            )
            indent = "  " * min(int(c.get("depth") or 0), 5)
            stage = str(c.get("stage") or "unread")
            stage_zh = STAGE_ZH.get(stage, stage)
            badges: list[str] = [stage_zh]
            if str(c.get("explain_article") or "").strip():
                badges.append("已寫講義")
            n_cnt = len(c.get("feynman_notes") or [])
            if n_cnt > 0:
                badges.append(f"{n_cnt} 則筆記")
            badge_str = f" — `{' · '.join(badges)}`"
            lines.append(f"{indent}- {wikilink_for_note(note_path, c['title'])}{badge_str}")

        prereqs = topic.get("prerequisites") or []
        if prereqs:
            lines.extend(["", "## 前置知識檢查", ""])
            for p in prereqs:
                checked = "x" if p.get("status") in ("known", "remediated") else " "
                desc = f" — {p['description']}" if p.get("description") else ""
                lines.append(f"- [{checked}] **{p['title']}**{desc}")

        ref_docs = topic.get("reference_docs") or []
        if ref_docs:
            lines.extend(["", "## 權威參考文件", ""])
            for d in ref_docs:
                ch = f"[{d['chapters']}] " if d.get("chapters") else ""
                focus = f"（{d['focus']}）" if d.get("focus") else ""
                lines.append(f"- {ch}**{d.get('title', '')}**{focus}")

        return "\n".join(lines).rstrip() + "\n"

    # ---------------- Two-Way Sync Operations ----------------

    def _backfill_explain_from_messages_if_empty(self, concept: dict[str, Any]) -> dict[str, Any]:
        """If a unit has no fixed explain_article yet, promote its latest mentor explain message."""
        if str(concept.get("explain_article") or "").strip():
            return concept
        latest_explain = self.storage.get_latest_explain_message(
            concept["topic_id"], concept["id"]
        )
        if not latest_explain:
            return concept
        content = str(latest_explain.get("content") or "").strip()
        if not content or "離線自檢模式（`agy acp` 暫時不可用）" in content:
            return concept
        updated = self.storage.set_concept_explain_article(
            concept["id"],
            content,
            updated_at=str(latest_explain.get("created_at") or ""),
        )
        return updated or concept

    def _locate_existing_disk_file(
        self,
        topic: dict[str, Any],
        concept: dict[str, Any],
        *,
        desired_path: str | None = None,
    ) -> tuple[str, Path] | None:
        """Locate the existing managed `.md` file on disk (preferring DB's recorded path)."""
        if not self.enabled:
            return None
        candidates: list[str] = []
        recorded = self._recorded_managed_path(concept)
        if recorded:
            candidates.append(recorded)
        if desired_path and desired_path not in candidates:
            candidates.append(desired_path)
        elif not candidates:
            candidates.append(self.ensure_concept_note_path(topic, concept))

        for rel in candidates:
            try:
                p = self._resolve_managed_path(rel)
            except ValueError:
                continue
            if p.is_file():
                return rel, p
        return None

    def pull_concept(
        self,
        concept_id: str,
        *,
        force: bool = False,
    ) -> dict[str, Any]:
        """Pull edits made directly in Shaodian Vault back into SQLite if the file changed."""
        concept = self.storage.get_concept(concept_id)
        if not concept:
            raise KeyError(f"Concept not found: {concept_id}")
        topic = self.storage.get_topic(concept["topic_id"])
        if not topic:
            raise KeyError(f"Topic not found: {concept['topic_id']}")

        if not self.enabled:
            return {"synced": False, "changed": False, "concept": concept, "reason": "vault_disabled"}

        desired_path = self.ensure_concept_note_path(topic, concept)
        located = self._locate_existing_disk_file(topic, concept, desired_path=desired_path)
        if not located:
            return {"synced": False, "changed": False, "concept": concept, "reason": "file_missing"}

        note_path, target = located
        stat = target.stat()
        mtime_ns = stat.st_mtime_ns
        recorded_mtime = int(concept.get("obsidian_mtime_ns") or 0)
        if not force and recorded_mtime > 0 and mtime_ns == recorded_mtime:
            return {
                "synced": True,
                "changed": False,
                "concept": concept,
                "note_path": note_path,
                "mtime_ns": mtime_ns,
                "reason": "up_to_date",
            }

        try:
            raw_text = target.read_text(encoding="utf-8")
        except Exception as exc:
            logger.warning("Failed to read Shaodian note %s: %s", target, exc)
            return {"synced": False, "changed": False, "concept": concept, "reason": f"read_error:{exc}"}

        parsed = parse_unit_markdown(raw_text, existing_notes=concept.get("feynman_notes") or [])

        changed_fields: list[str] = []
        current_explain = _normalize_compare_text(str(concept.get("explain_article") or ""))
        disk_explain = _normalize_compare_text(parsed["explain_article"])
        if parsed["has_explain"] and disk_explain != current_explain:
            # Avoid wiping a non-empty DB explain article if disk only holds the placeholder
            # AND this file had never been tracked before
            if disk_explain or recorded_mtime > 0:
                self.storage.set_concept_explain_article(concept_id, parsed["explain_article"])
                changed_fields.append("explain_article")

        if parsed["has_feynman"]:
            cur_notes = list(concept.get("feynman_notes") or [])
            new_notes = parsed["feynman_notes"]
            cur_sig = [
                (str(n.get("title") or "").strip(), _normalize_compare_text(str(n.get("content") or "")))
                for n in cur_notes
            ]
            new_sig = [
                (str(n.get("title") or "").strip(), _normalize_compare_text(str(n.get("content") or "")))
                for n in new_notes
            ]
            if new_sig != cur_sig:
                if new_notes or recorded_mtime > 0:
                    self.storage.update_concept(concept_id, {"feynman_notes": new_notes})
                    changed_fields.append("feynman_notes")

        self.storage.set_concept_obsidian_meta(
            concept_id, note_path=note_path, mtime_ns=mtime_ns
        )
        refreshed = self.storage.get_concept(concept_id) or concept
        return {
            "synced": True,
            "changed": bool(changed_fields),
            "changed_fields": changed_fields,
            "concept": refreshed,
            "note_path": note_path,
            "mtime_ns": mtime_ns,
            "extra_tail": parsed.get("extra_tail") or "",
        }

    def push_concept(
        self,
        concept_id: str,
        *,
        preserve_disk_explain: bool = False,
        preserve_disk_feynman: bool = False,
        update_moc: bool = True,
        path_by_id: dict[str, str] | None = None,
        extra_tail_override: str | None = None,
        cleanup_old_path: bool = True,
    ) -> dict[str, Any]:
        """Write a learning unit's integrated note atomically to Shaodian Vault.

        Automatically relocates the note to its canonical nested folder path if its
        position in the unit tree changed, preserving any learner-edited sections and
        cleaning up superseded managed files/empty folders safely.
        """
        concept = self.storage.get_concept(concept_id)
        if not concept:
            raise KeyError(f"Concept not found: {concept_id}")
        concept = self._backfill_explain_from_messages_if_empty(concept)
        topic = self.storage.get_topic_detail(concept["topic_id"])
        if not topic:
            raise KeyError(f"Topic not found: {concept['topic_id']}")

        all_concepts = topic.get("concepts") or []
        resolved_paths = (
            dict(path_by_id)
            if path_by_id is not None
            else self.compute_topic_note_paths(topic, all_concepts=all_concepts)
        )
        note_path = resolved_paths.get(str(concept_id)) or self.ensure_concept_note_path(
            topic, concept, all_concepts=all_concepts
        )
        if not self.enabled:
            return {"synced": False, "note_path": note_path, "concept": concept, "reason": "vault_disabled"}

        recorded_old = self._recorded_managed_path(concept)
        target = self._resolve_managed_path(note_path)

        # Locate existing disk source (could be at old flat/previous path before relocation)
        disk_source_path: Path | None = None
        if recorded_old:
            try:
                old_p = self._resolve_managed_path(recorded_old)
                if old_p.is_file():
                    disk_source_path = old_p
            except ValueError:
                pass
        if disk_source_path is None and target.is_file():
            disk_source_path = target

        extra_tail = extra_tail_override if extra_tail_override is not None else ""
        if disk_source_path is not None:
            try:
                disk_text = disk_source_path.read_text(encoding="utf-8")
                disk_stat = disk_source_path.stat()
                disk_changed = (
                    int(concept.get("obsidian_mtime_ns") or 0) > 0
                    and disk_stat.st_mtime_ns != int(concept.get("obsidian_mtime_ns") or 0)
                )
                parsed_disk = parse_unit_markdown(
                    disk_text, existing_notes=concept.get("feynman_notes") or []
                )
                if extra_tail_override is None:
                    extra_tail = parsed_disk.get("extra_tail") or ""
                if disk_changed:
                    if preserve_disk_explain and parsed_disk["has_explain"]:
                        disk_exp = _normalize_compare_text(parsed_disk["explain_article"])
                        if disk_exp != _normalize_compare_text(str(concept.get("explain_article") or "")):
                            self.storage.set_concept_explain_article(
                                concept_id, parsed_disk["explain_article"]
                            )
                            concept = self.storage.get_concept(concept_id) or concept
                    if preserve_disk_feynman and parsed_disk["has_feynman"]:
                        self.storage.update_concept(
                            concept_id, {"feynman_notes": parsed_disk["feynman_notes"]}
                        )
                        concept = self.storage.get_concept(concept_id) or concept
            except Exception as exc:
                logger.warning("Pre-push read of %s failed (continuing safely): %s", disk_source_path, exc)

        sources = self.storage.list_unit_sources(concept_id)
        md = self.render_unit_markdown(
            topic=topic,
            concept=concept,
            all_concepts=all_concepts,
            sources=sources,
            extra_tail=extra_tail,
            path_by_id=resolved_paths,
        )
        new_mtime = self._atomic_write_text(target, md)
        self.storage.set_concept_obsidian_meta(
            concept_id, note_path=note_path, mtime_ns=new_mtime
        )

        relocated = bool(recorded_old and recorded_old != note_path)
        if relocated and cleanup_old_path:
            # Only remove old path if no other unit in this topic maps to it
            occupied_by_other = any(
                cid != str(concept_id) and p == recorded_old
                for cid, p in resolved_paths.items()
            )
            if not occupied_by_other:
                topic_folder_rel = f"{MANAGED_NAMESPACE}/{self.ensure_topic_folder(topic)}"
                self._safe_remove_stale_file(recorded_old, topic_folder_rel)

        if update_moc:
            try:
                self.push_topic_moc(topic["id"], path_by_id=resolved_paths)
            except Exception:
                logger.exception("Failed updating topic MOC for %s", topic["id"])

        refreshed = self.storage.get_concept(concept_id) or concept
        return {
            "synced": True,
            "note_path": note_path,
            "relocated_from": recorded_old if relocated else "",
            "mtime_ns": new_mtime,
            "concept": refreshed,
            "links": self.get_concept_links(topic, refreshed, all_concepts=all_concepts),
        }

    def push_topic_moc(
        self,
        topic_id: str,
        *,
        path_by_id: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Write/refresh the topic's `00-主題總覽.md` hub note."""
        topic = self.storage.get_topic_detail(topic_id)
        if not topic:
            raise KeyError(f"Topic not found: {topic_id}")
        moc_path = self.topic_moc_rel_path(topic)
        if not self.enabled:
            return {"synced": False, "moc_path": moc_path}
        concepts = topic.get("concepts") or []
        md = self.render_topic_moc_markdown(
            topic=topic,
            all_concepts=concepts,
            path_by_id=path_by_id,
        )
        target = self._resolve_managed_path(moc_path)
        mtime_ns = self._atomic_write_text(target, md)
        return {"synced": True, "moc_path": moc_path, "mtime_ns": mtime_ns}

    def sync_concept(self, concept_id: str, *, force_pull: bool = False) -> dict[str, Any]:
        """Ensure two-way consistency for a single learning unit.

        - If the Vault file exists and changed externally (or `force_pull=True`), pulls
          the latest edits into SQLite first.
        - If the Vault file sits at an outdated path vs the current unit tree, relocates
          it cleanly to the nested folder path.
        - If the Vault file does not exist yet, creates it atomically from SQLite.
        """
        concept = self.storage.get_concept(concept_id)
        if not concept:
            raise KeyError(f"Concept not found: {concept_id}")
        concept = self._backfill_explain_from_messages_if_empty(concept)
        topic = self.storage.get_topic(concept["topic_id"])
        if not topic:
            raise KeyError(f"Topic not found: {concept['topic_id']}")

        links = self.get_concept_links(topic, concept)
        if not self.enabled:
            return {
                "synced": False,
                "pulled": False,
                "pushed": False,
                "changed": False,
                "concept": concept,
                "links": links,
            }

        desired_path = self.ensure_concept_note_path(topic, concept)
        located = self._locate_existing_disk_file(topic, concept, desired_path=desired_path)
        if located:
            cur_path, _ = located
            res = self.pull_concept(concept_id, force=force_pull)
            refreshed = res["concept"]
            # If the file sits at an outdated flat/old path, relocate it now
            if cur_path != desired_path:
                push_res = self.push_concept(
                    concept_id,
                    preserve_disk_explain=True,
                    preserve_disk_feynman=True,
                    update_moc=True,
                )
                refreshed = push_res["concept"]
                changed_fields = list(res.get("changed_fields") or [])
                changed_fields.append("relocated_vault_note")
                return {
                    "synced": True,
                    "pulled": True,
                    "pushed": True,
                    "changed": True,
                    "changed_fields": changed_fields,
                    "concept": refreshed,
                    "links": push_res.get("links") or self.get_concept_links(topic, refreshed),
                }
            return {
                "synced": True,
                "pulled": True,
                "pushed": False,
                "changed": bool(res.get("changed")),
                "changed_fields": res.get("changed_fields") or [],
                "concept": refreshed,
                "links": self.get_concept_links(topic, refreshed),
            }

        res = self.push_concept(concept_id, update_moc=True)
        refreshed = res["concept"]
        return {
            "synced": True,
            "pulled": False,
            "pushed": True,
            "changed": True,
            "changed_fields": ["created_vault_note"],
            "concept": refreshed,
            "links": res.get("links") or self.get_concept_links(topic, refreshed),
        }

    def reconcile_topic_tree(
        self,
        topic_id: str,
        *,
        pull_first: bool = True,
        create_missing: bool = True,
        ensure_ids: list[str] | set[str] | None = None,
    ) -> dict[str, Any]:
        """Two-phase lossless reconciliation of a topic's nested folder hierarchy in Vault.

        Phase 1: Pull latest edits & capture custom `extra_tail` from every existing disk file.
        Phase 2: Compute canonical nested paths for the entire unit tree.
        Phase 3: Atomically write every targeted unit to its new nested path (with fresh WikiLinks).
        Phase 4: Safely delete superseded old managed files (`old_paths - written_paths`),
                 prune empty subfolders inside the topic folder, and refresh `00-主題總覽.md`.
        """
        topic = self.storage.get_topic_detail(topic_id)
        if not topic:
            raise KeyError(f"Topic not found: {topic_id}")
        concepts = topic.get("concepts") or []
        if not self.enabled:
            return {
                "synced": False,
                "total": len(concepts),
                "pulled": 0,
                "pushed": 0,
                "relocated": 0,
                "links": self.get_topic_links(topic),
            }

        ensure_set = {str(x) for x in (ensure_ids or [])}
        topic_folder_rel = f"{MANAGED_NAMESPACE}/{self.ensure_topic_folder(topic)}"

        # Phase 1: Pull existing disk edits & capture extra_tail before any path moves
        pulled_cnt = 0
        had_disk_file: set[str] = set()
        recorded_old_paths: dict[str, str] = {}
        extra_tails: dict[str, str] = {}

        for c in concepts:
            cid = str(c["id"])
            old_rel = self._recorded_managed_path(c)
            if old_rel:
                try:
                    old_abs = self._resolve_managed_path(old_rel)
                    if old_abs.is_file():
                        had_disk_file.add(cid)
                        recorded_old_paths[cid] = old_rel
                        # Read extra_tail directly so it survives relocation even if mtime unchanged
                        try:
                            raw_txt = old_abs.read_text(encoding="utf-8")
                            parsed_old = parse_unit_markdown(
                                raw_txt, existing_notes=c.get("feynman_notes") or []
                            )
                            extra_tails[cid] = parsed_old.get("extra_tail") or ""
                        except Exception:
                            pass
                except ValueError:
                    pass
            if pull_first and cid in had_disk_file:
                p_res = self.pull_concept(cid)
                if p_res.get("changed"):
                    pulled_cnt += 1

        # Phase 2: Re-read fresh concepts & compute canonical nested folder paths
        fresh_topic = self.storage.get_topic_detail(topic_id) or topic
        fresh_concepts = fresh_topic.get("concepts") or []
        desired_paths = self.compute_topic_note_paths(fresh_topic, all_concepts=fresh_concepts)

        # Also inspect desired_path in case a file already exists there without DB record
        for c in fresh_concepts:
            cid = str(c["id"])
            if cid not in had_disk_file:
                dp = desired_paths.get(cid, "")
                if dp:
                    try:
                        dp_abs = self._resolve_managed_path(dp)
                        if dp_abs.is_file():
                            had_disk_file.add(cid)
                            recorded_old_paths[cid] = dp
                            if pull_first:
                                p_res = self.pull_concept(cid)
                                if p_res.get("changed"):
                                    pulled_cnt += 1
                    except ValueError:
                        pass

        # Phase 3: Write every targeted unit atomically to its desired nested path
        pushed_cnt = 0
        relocated_cnt = 0
        written_paths: set[str] = set()

        for c in fresh_concepts:
            cid = str(c["id"])
            should_write = (
                create_missing
                or cid in had_disk_file
                or cid in ensure_set
            )
            if not should_write:
                continue
            res = self.push_concept(
                cid,
                preserve_disk_explain=True,
                preserve_disk_feynman=True,
                update_moc=False,
                path_by_id=desired_paths,
                extra_tail_override=extra_tails.get(cid, ""),
                cleanup_old_path=False,  # Deferred to Phase 4 set-diff cleanup
            )
            new_p = str(res.get("note_path") or "")
            if new_p:
                written_paths.add(new_p)
            old_p = recorded_old_paths.get(cid, "")
            if old_p and new_p and old_p != new_p:
                relocated_cnt += 1
            pushed_cnt += 1

        # Phase 4: Remove superseded old managed files (set difference guarantees zero collision)
        stale_paths = set(recorded_old_paths.values()) - written_paths
        for stale_rel in sorted(stale_paths):
            self._safe_remove_stale_file(stale_rel, topic_folder_rel)

        # Refresh topic MOC if any notes exist or were written
        if create_missing or written_paths or had_disk_file:
            self.push_topic_moc(topic_id, path_by_id=desired_paths)

        final_topic = self.storage.get_topic_detail(topic_id) or fresh_topic
        return {
            "synced": True,
            "total": len(fresh_concepts),
            "pulled": pulled_cnt,
            "pushed": pushed_cnt,
            "relocated": relocated_cnt,
            "links": self.get_topic_links(final_topic),
        }

    def sync_topic(self, topic_id: str, *, pull_first: bool = True) -> dict[str, Any]:
        """Two-way sync every unit in a topic into nested folders and refresh `00-主題總覽.md`."""
        return self.reconcile_topic_tree(
            topic_id,
            pull_first=pull_first,
            create_missing=True,
        )

    def safe_push_concept(
        self,
        concept_id: str,
        *,
        preserve_disk_explain: bool = False,
        preserve_disk_feynman: bool = False,
        update_moc: bool = True,
    ) -> dict[str, Any] | None:
        """Best-effort push that logs rather than failing main API flows if Vault is unavailable."""
        if not self.enabled:
            return None
        try:
            return self.push_concept(
                concept_id,
                preserve_disk_explain=preserve_disk_explain,
                preserve_disk_feynman=preserve_disk_feynman,
                update_moc=update_moc,
            )
        except Exception:
            logger.exception("Obsidian push failed for concept %s", concept_id)
            return None

    def safe_pull_concept(self, concept_id: str, *, force: bool = False) -> dict[str, Any] | None:
        if not self.enabled:
            return None
        try:
            return self.pull_concept(concept_id, force=force)
        except Exception:
            logger.exception("Obsidian pull failed for concept %s", concept_id)
            return None

    def safe_refresh_topic_links(
        self,
        topic_id: str,
        *,
        ensure_ids: list[str] | set[str] | None = None,
    ) -> None:
        """Reconcile nested folder structure, navigation links & MOC after any tree change."""
        if not self.enabled:
            return
        try:
            self.reconcile_topic_tree(
                topic_id,
                pull_first=True,
                create_missing=False,
                ensure_ids=ensure_ids,
            )
        except Exception:
            logger.exception("Obsidian topic link refresh failed for %s", topic_id)
