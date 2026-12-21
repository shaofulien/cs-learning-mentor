"""SQLite Knowledge Memory — Single Source of Truth for CS Learning Mentor OS.

Every learning record, concept mastery stage, 6-dimension 0-4 score,
misconception, unresolved question, concept-level SRS schedule, pinned
interactive widget, and Assessor audit trail (with 1-click Veto rollback)
is persisted atomically in SQLite.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import uuid
from pathlib import Path
from typing import Any

from .models import (
    ALL_DIMENSIONS,
    ASSESSABLE_DIMENSIONS,
    DIMENSION_LABELS,
    STAGE_ORDER,
    AssessorOutput,
)
from .srs import (
    clamp_dimension_delta,
    compute_dimension_weights,
    compute_next_review,
    compute_retention_score,
    is_evidence_grounded,
    iso_utc,
    parse_iso,
    utc_now,
)

DEFAULT_TEACHER_MODEL = "gemini-4-neon-high"
DEFAULT_ASSESSOR_MODEL = "gemini-4-hydrogen-medium"


def _jdump(val: Any) -> str:
    return json.dumps(val, ensure_ascii=False)


def _jload(val: str | None, default: Any) -> Any:
    if not val:
        return default
    try:
        return json.loads(val)
    except Exception:
        return default


def _new_id(prefix: str = "") -> str:
    tok = uuid.uuid4().hex[:12]
    return f"{prefix}_{tok}" if prefix else tok


def _derive_note_title(title: str, content: str, index_hint: int = 1) -> str:
    cleaned_title = (title or "").strip()
    if cleaned_title:
        return cleaned_title[:200]
    for raw_line in (content or "").splitlines():
        line = re.sub(r"^[#>*\-\d.\s]+", "", raw_line).strip()
        if line:
            return line[:48] + ("…" if len(line) > 48 else "")
    return f"費曼筆記 {index_hint}"


def _normalize_feynman_notes(raw_notes: Any) -> list[dict[str, Any]]:
    if not isinstance(raw_notes, list):
        return []
    now = iso_utc(utc_now())
    out: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_notes, start=1):
        if not isinstance(item, dict):
            continue
        raw_title = str(item.get("title") or "")
        raw_content = str(item.get("content") or "")
        if not raw_title.strip() and not raw_content.strip():
            continue
        created = str(item.get("created_at") or "").strip() or now
        updated = str(item.get("updated_at") or "").strip() or created
        out.append(
            {
                "id": str(item.get("id") or "").strip() or _new_id("fnote"),
                "title": _derive_note_title(raw_title, raw_content, idx),
                "content": raw_content,
                "created_at": created,
                "updated_at": updated,
            }
        )
    return out


def _compose_legacy_feynman_note(notes: list[dict[str, Any]]) -> str:
    if not notes:
        return ""
    if len(notes) == 1 and not notes[0].get("content"):
        return str(notes[0].get("title") or "")
    parts: list[str] = []
    for idx, n in enumerate(notes, start=1):
        t = str(n.get("title") or f"費曼筆記 {idx}").strip()
        body = str(n.get("content") or "").strip()
        parts.append(f"{idx}. {t}\n{body}" if body else f"{idx}. {t}")
    return "\n\n".join(parts)


SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS topics (
    id TEXT PRIMARY KEY,
    slug TEXT UNIQUE NOT NULL,
    title TEXT NOT NULL,
    domain TEXT NOT NULL,
    characteristics_json TEXT NOT NULL DEFAULT '[]',
    dimension_weights_json TEXT NOT NULL DEFAULT '{}',
    description TEXT NOT NULL DEFAULT '',
    difficulty TEXT NOT NULL DEFAULT 'beginner',
    source_status TEXT NOT NULL DEFAULT 'ai_draft_unverified',
    reference_docs_json TEXT NOT NULL DEFAULT '[]',
    capstone_questions_json TEXT NOT NULL DEFAULT '[]',
    obsidian_folder TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS prerequisites (
    id TEXT PRIMARY KEY,
    topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'unknown',
    diagnostic_note TEXT NOT NULL DEFAULT '',
    order_idx INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS concepts (
    id TEXT PRIMARY KEY,
    topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    parent_concept_id TEXT REFERENCES concepts(id) ON DELETE CASCADE,
    depth INTEGER NOT NULL DEFAULT 0,
    slug TEXT NOT NULL DEFAULT '',
    chapter_num INTEGER NOT NULL DEFAULT 1,
    chapter_title TEXT NOT NULL DEFAULT '',
    order_idx INTEGER NOT NULL DEFAULT 0,
    title TEXT NOT NULL,
    summary TEXT NOT NULL DEFAULT '',
    analogy TEXT NOT NULL DEFAULT '',
    core_mechanisms_json TEXT NOT NULL DEFAULT '[]',
    scope_exclusions_json TEXT NOT NULL DEFAULT '[]',
    context_links_json TEXT NOT NULL DEFAULT '[]',
    practical_applications_json TEXT NOT NULL DEFAULT '[]',
    common_misconceptions_json TEXT NOT NULL DEFAULT '[]',
    learning_objectives_json TEXT NOT NULL DEFAULT '[]',
    depends_on_json TEXT NOT NULL DEFAULT '[]',
    reference_hint TEXT NOT NULL DEFAULT '',
    blueprint_status TEXT NOT NULL DEFAULT '',
    stage TEXT NOT NULL DEFAULT 'unread',
    difficulty TEXT NOT NULL DEFAULT 'beginner',
    srs_step INTEGER NOT NULL DEFAULT 0,
    srs_interval_days INTEGER NOT NULL DEFAULT 1,
    next_review_at TEXT,
    last_reviewed_at TEXT,
    feynman_note TEXT NOT NULL DEFAULT '',
    feynman_notes_json TEXT NOT NULL DEFAULT '[]',
    explain_article TEXT NOT NULL DEFAULT '',
    explain_updated_at TEXT NOT NULL DEFAULT '',
    obsidian_note_path TEXT NOT NULL DEFAULT '',
    obsidian_mtime_ns INTEGER NOT NULL DEFAULT 0,
    source_status TEXT NOT NULL DEFAULT 'ai_draft_unverified',
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dimension_scores (
    topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    concept_id TEXT NOT NULL DEFAULT '',
    dimension TEXT NOT NULL,
    score INTEGER NOT NULL DEFAULT 0,
    evidence_quote TEXT NOT NULL DEFAULT '',
    reasoning TEXT NOT NULL DEFAULT '',
    source TEXT NOT NULL DEFAULT 'initial',
    updated_at TEXT NOT NULL,
    PRIMARY KEY (topic_id, concept_id, dimension)
);

CREATE TABLE IF NOT EXISTS misconceptions (
    id TEXT PRIMARY KEY,
    topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    concept_id TEXT,
    description TEXT NOT NULL,
    evidence_quote TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    resolution_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    resolved_at TEXT
);

CREATE TABLE IF NOT EXISTS unresolved_questions (
    id TEXT PRIMARY KEY,
    topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    concept_id TEXT,
    question TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    answer_note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id TEXT PRIMARY KEY,
    topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    concept_id TEXT,
    role TEXT NOT NULL,
    command TEXT NOT NULL DEFAULT 'free',
    strategy_tags_json TEXT NOT NULL DEFAULT '[]',
    content TEXT NOT NULL,
    thoughts TEXT NOT NULL DEFAULT '',
    closed_book INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS assessment_audits (
    id TEXT PRIMARY KEY,
    topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    concept_id TEXT,
    message_id TEXT,
    assessor_model TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    raw_json TEXT NOT NULL DEFAULT '{}',
    applied_changes_json TEXT NOT NULL DEFAULT '{}',
    previous_snapshot_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'applied',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS review_logs (
    id TEXT PRIMARY KEY,
    topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    concept_id TEXT NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
    recall_score INTEGER NOT NULL,
    prev_step INTEGER NOT NULL,
    new_step INTEGER NOT NULL,
    interval_days INTEGER NOT NULL,
    elapsed_days REAL NOT NULL DEFAULT 0,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS saved_widgets (
    id TEXT PRIMARY KEY,
    topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    concept_id TEXT,
    slug TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    html_content TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'ai_generated',
    pinned INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

-- NotebookLM-style per-unit sources (each learning unit owns its own source notebook)
CREATE TABLE IF NOT EXISTS unit_sources (
    id TEXT PRIMARY KEY,
    topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    concept_id TEXT NOT NULL REFERENCES concepts(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    kind TEXT NOT NULL DEFAULT 'web',
    origin TEXT NOT NULL DEFAULT 'auto',
    title TEXT NOT NULL DEFAULT '',
    url TEXT NOT NULL DEFAULT '',
    domain TEXT NOT NULL DEFAULT '',
    tier INTEGER NOT NULL DEFAULT 3,
    status TEXT NOT NULL DEFAULT 'ready',
    enabled INTEGER NOT NULL DEFAULT 1,
    relevance INTEGER NOT NULL DEFAULT 2,
    note TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    char_count INTEGER NOT NULL DEFAULT 0,
    meta_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS source_chunks (
    id TEXT PRIMARY KEY,
    source_id TEXT NOT NULL REFERENCES unit_sources(id) ON DELETE CASCADE,
    concept_id TEXT NOT NULL,
    idx INTEGER NOT NULL,
    heading TEXT NOT NULL DEFAULT '',
    text TEXT NOT NULL,
    selected INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS research_jobs (
    concept_id TEXT PRIMARY KEY REFERENCES concepts(id) ON DELETE CASCADE,
    topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'queued',
    message TEXT NOT NULL DEFAULT '',
    queries_json TEXT NOT NULL DEFAULT '[]',
    candidates_count INTEGER NOT NULL DEFAULT 0,
    sources_added INTEGER NOT NULL DEFAULT 0,
    started_at TEXT,
    finished_at TEXT,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_concepts_topic ON concepts(topic_id, chapter_num, order_idx);
CREATE INDEX IF NOT EXISTS idx_unit_sources_concept ON unit_sources(concept_id, seq);
CREATE INDEX IF NOT EXISTS idx_unit_sources_topic_url ON unit_sources(topic_id, url);
CREATE INDEX IF NOT EXISTS idx_source_chunks_source ON source_chunks(source_id, idx);
CREATE INDEX IF NOT EXISTS idx_messages_topic ON messages(topic_id, created_at);
CREATE INDEX IF NOT EXISTS idx_review_logs_concept ON review_logs(concept_id, created_at);
CREATE INDEX IF NOT EXISTS idx_audits_topic ON assessment_audits(topic_id, created_at);
"""


class MentorStorage:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA_SQL)
            self._migrate_schema()
            self._ensure_default_settings()

    def _migrate_schema(self) -> None:
        """Idempotently migrate existing SQLite databases without data loss."""
        topic_cols = {
            str(r["name"])
            for r in self._conn.execute("PRAGMA table_info(topics)").fetchall()
        }
        cols = {
            str(r["name"])
            for r in self._conn.execute("PRAGMA table_info(concepts)").fetchall()
        }
        changed = False
        if "obsidian_folder" not in topic_cols:
            self._conn.execute(
                "ALTER TABLE topics ADD COLUMN obsidian_folder TEXT NOT NULL DEFAULT ''"
            )
            changed = True
        if "parent_concept_id" not in cols:
            self._conn.execute(
                "ALTER TABLE concepts ADD COLUMN parent_concept_id TEXT REFERENCES concepts(id) ON DELETE CASCADE"
            )
            changed = True
        if "depth" not in cols:
            self._conn.execute(
                "ALTER TABLE concepts ADD COLUMN depth INTEGER NOT NULL DEFAULT 0"
            )
            changed = True
        if "feynman_notes_json" not in cols:
            self._conn.execute(
                "ALTER TABLE concepts ADD COLUMN feynman_notes_json TEXT NOT NULL DEFAULT '[]'"
            )
            changed = True
        if "scope_exclusions_json" not in cols:
            self._conn.execute(
                "ALTER TABLE concepts ADD COLUMN scope_exclusions_json TEXT NOT NULL DEFAULT '[]'"
            )
            changed = True
        if "context_links_json" not in cols:
            self._conn.execute(
                "ALTER TABLE concepts ADD COLUMN context_links_json TEXT NOT NULL DEFAULT '[]'"
            )
            changed = True
        if "blueprint_status" not in cols:
            self._conn.execute(
                "ALTER TABLE concepts ADD COLUMN blueprint_status TEXT NOT NULL DEFAULT ''"
            )
            changed = True
        if "explain_article" not in cols:
            self._conn.execute(
                "ALTER TABLE concepts ADD COLUMN explain_article TEXT NOT NULL DEFAULT ''"
            )
            changed = True
        if "explain_updated_at" not in cols:
            self._conn.execute(
                "ALTER TABLE concepts ADD COLUMN explain_updated_at TEXT NOT NULL DEFAULT ''"
            )
            changed = True
        if "obsidian_note_path" not in cols:
            self._conn.execute(
                "ALTER TABLE concepts ADD COLUMN obsidian_note_path TEXT NOT NULL DEFAULT ''"
            )
            changed = True
        if "obsidian_mtime_ns" not in cols:
            self._conn.execute(
                "ALTER TABLE concepts ADD COLUMN obsidian_mtime_ns INTEGER NOT NULL DEFAULT 0"
            )
            changed = True
        if changed:
            self._conn.commit()
        self._migrate_legacy_feynman_notes()
        self._migrate_legacy_explain_articles()
        self._migrate_chapters_to_units()

    def _migrate_legacy_explain_articles(self) -> None:
        """Backfill fixed `explain_article` from latest mentor explain message when empty."""
        rows = self._conn.execute(
            "SELECT id, topic_id FROM concepts WHERE explain_article = ''"
        ).fetchall()
        updated_any = False
        for r in rows:
            msg = self._conn.execute(
                "SELECT content, created_at FROM messages "
                "WHERE topic_id=? AND concept_id=? AND role='mentor' AND command='explain' "
                "ORDER BY created_at DESC LIMIT 1",
                (r["topic_id"], r["id"]),
            ).fetchone()
            if not msg:
                continue
            body = str(msg["content"] or "").strip()
            if not body or "離線自檢模式（`agy acp` 暫時不可用）" in body:
                continue
            self._conn.execute(
                "UPDATE concepts SET explain_article=?, explain_updated_at=? WHERE id=?",
                (body, str(msg["created_at"] or ""), r["id"]),
            )
            updated_any = True
        if updated_any:
            self._conn.commit()

    def _migrate_legacy_feynman_notes(self) -> None:
        """Promote any legacy single `feynman_note` strings into `feynman_notes_json`."""
        rows = self._conn.execute(
            "SELECT id, feynman_note, feynman_notes_json, updated_at FROM concepts WHERE feynman_note != ''"
        ).fetchall()
        now = iso_utc(utc_now())
        updated_any = False
        for r in rows:
            existing = _jload(r["feynman_notes_json"], [])
            if existing:
                continue
            raw_text = str(r["feynman_note"] or "").strip()
            if not raw_text:
                continue
            ts = str(r["updated_at"] or "").strip() or now
            migrated = [
                {
                    "id": _new_id("fnote"),
                    "title": _derive_note_title("", raw_text, 1),
                    "content": raw_text,
                    "created_at": ts,
                    "updated_at": ts,
                }
            ]
            self._conn.execute(
                "UPDATE concepts SET feynman_notes_json = ? WHERE id = ?",
                (_jdump(migrated), r["id"]),
            )
            updated_any = True
        if updated_any:
            self._conn.commit()

    def _migrate_chapters_to_units(self) -> None:
        """Promote legacy non-unit chapter containers into first-class L0 Learning Units.

        After this idempotent migration, ONLY the `Concept` (學習單元) object exists
        in the hierarchy: `Ch1 · ...` is a real studyable L0 unit, its former root
        concepts become L1 child units (`parent_concept_id = ch_unit.id`), and any
        deeper spawned subunits shift cleanly to L2, L3, ... with zero data loss.
        """
        flag = self._conn.execute(
            "SELECT value FROM settings WHERE key='unit_tree_v2_migrated'"
        ).fetchone()
        if flag and str(flag["value"]) == "1":
            return

        topics = self._conn.execute(
            "SELECT id, difficulty, source_status FROM topics"
        ).fetchall()
        now = iso_utc(utc_now())

        for t in topics:
            tid = str(t["id"])
            all_rows = [
                dict(r)
                for r in self._conn.execute(
                    "SELECT * FROM concepts WHERE topic_id=? ORDER BY chapter_num ASC, order_idx ASC, id ASC",
                    (tid,),
                ).fetchall()
            ]
            if not all_rows:
                continue

            id_set = {str(r["id"]) for r in all_rows}
            children_by_parent: dict[str, list[dict[str, Any]]] = {}
            roots: list[dict[str, Any]] = []
            for r in all_rows:
                pid = r.get("parent_concept_id")
                if pid and str(pid) in id_set:
                    children_by_parent.setdefault(str(pid), []).append(r)
                else:
                    roots.append(r)

            groups: list[tuple[int, str, list[dict[str, Any]]]] = []
            group_idx_map: dict[tuple[int, str], int] = {}
            for r in roots:
                ch_num = int(r.get("chapter_num") or 1)
                ch_title = str(r.get("chapter_title") or "").strip()
                key = (ch_num, ch_title)
                if key not in group_idx_map:
                    group_idx_map[key] = len(groups)
                    groups.append((ch_num, ch_title, []))
                groups[group_idx_map[key]][2].append(r)

            for g_order, (ch_num, ch_title, group_roots) in enumerate(groups):
                ch_label = (
                    ch_title
                    if re.match(r"^(?:ch\s*\d+|第\s*\d+\s*章)", ch_title, re.IGNORECASE)
                    else (f"Ch{ch_num} · {ch_title}" if ch_title else f"Ch{ch_num}")
                )

                # Skip wrapping if this group is already a standalone root unit
                if len(group_roots) == 1:
                    only_title = str(group_roots[0].get("title") or "").strip()
                    if (
                        not ch_title
                        or only_title == ch_label
                        or only_title == ch_title
                        or re.match(r"^(?:ch\s*\d+|第\s*\d+\s*章)", only_title, re.IGNORECASE)
                    ):
                        self._conn.execute(
                            "UPDATE concepts SET order_idx=?, depth=0 WHERE id=?",
                            (g_order, group_roots[0]["id"]),
                        )
                        continue

                ch_cid = _new_id("con")
                child_names = "、".join(str(r["title"])[:60] for r in group_roots)
                ch_summary = (
                    f"統整「{ch_title or ch_label}」的全局心智模型與核心架構，涵蓋子單元：{child_names}。"
                )
                ch_mechs = [
                    f"{r['title']}：{str(r.get('summary') or '')[:120]}"
                    if r.get("summary")
                    else str(r["title"])
                    for r in group_roots[:6]
                ]
                ch_objs = [
                    f"能從全局視角說清「{ch_title or ch_label}」的核心定位與各子單元之間的因果協作。"
                ]
                ch_deps = [str(r["id"]) for r in group_roots]
                ch_ref = next(
                    (str(r["reference_hint"]) for r in group_roots if r.get("reference_hint")),
                    "",
                )
                ch_diff = str(group_roots[0].get("difficulty") or t["difficulty"] or "beginner")
                ch_src = str(
                    group_roots[0].get("source_status") or t["source_status"] or "ai_draft_unverified"
                )

                self._conn.execute(
                    """
                    INSERT INTO concepts(
                        id, topic_id, parent_concept_id, depth, slug, chapter_num, chapter_title,
                        order_idx, title, summary, analogy, core_mechanisms_json,
                        practical_applications_json, common_misconceptions_json,
                        learning_objectives_json, depends_on_json, reference_hint, stage,
                        difficulty, srs_step, srs_interval_days, feynman_note, source_status, updated_at
                    ) VALUES (?, ?, NULL, 0, ?, ?, ?, ?, ?, ?, '', ?, '[]', '[]', ?, ?, ?, 'unread', ?, 0, 1, '', ?, ?)
                    """,
                    (
                        ch_cid,
                        tid,
                        f"ch{ch_num}-{ch_cid}",
                        ch_num,
                        ch_title,
                        g_order,
                        ch_label,
                        ch_summary,
                        _jdump(ch_mechs),
                        _jdump(ch_objs),
                        _jdump(ch_deps),
                        ch_ref,
                        ch_diff,
                        ch_src,
                        now,
                    ),
                )
                for dim in ALL_DIMENSIONS:
                    self._conn.execute(
                        """
                        INSERT OR IGNORE INTO dimension_scores(
                            topic_id, concept_id, dimension, score, evidence_quote, reasoning, source, updated_at
                        ) VALUES (?, ?, ?, 0, '', '', 'initial', ?)
                        """,
                        (tid, ch_cid, dim, now),
                    )

                def _set_subtree_depth(node_id: str, new_depth: int) -> None:
                    self._conn.execute(
                        "UPDATE concepts SET depth=? WHERE id=?",
                        (new_depth, node_id),
                    )
                    for kid in children_by_parent.get(node_id, []):
                        _set_subtree_depth(str(kid["id"]), new_depth + 1)

                for sub_idx, r in enumerate(group_roots):
                    rid = str(r["id"])
                    self._conn.execute(
                        "UPDATE concepts SET parent_concept_id=?, order_idx=? WHERE id=?",
                        (ch_cid, sub_idx, rid),
                    )
                    _set_subtree_depth(rid, 1)

        self._conn.execute(
            "INSERT OR REPLACE INTO settings(key, value) VALUES ('unit_tree_v2_migrated', '1')"
        )
        self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _ensure_default_settings(self) -> None:
        defaults = {
            "teacher_model": DEFAULT_TEACHER_MODEL,
            "assessor_model": DEFAULT_ASSESSOR_MODEL,
            "voice_mode": "auto",
        }
        for k, v in defaults.items():
            self._conn.execute(
                "INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (k, v)
            )
        self._conn.commit()

    # ---------------- settings ----------------
    def get_settings(self) -> dict[str, str]:
        with self._lock:
            rows = self._conn.execute("SELECT key, value FROM settings").fetchall()
            return {str(r["key"]): str(r["value"]) for r in rows}

    def update_settings(self, updates: dict[str, str]) -> dict[str, str]:
        with self._lock:
            for k, v in updates.items():
                if v is not None:
                    self._conn.execute(
                        "INSERT INTO settings(key, value) VALUES (?, ?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        (k, str(v)),
                    )
            self._conn.commit()
            return self.get_settings()

    # ---------------- topics ----------------
    def list_topics(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM topics ORDER BY created_at ASC"
            ).fetchall()
            result = []
            now_iso = iso_utc(utc_now())
            for r in rows:
                t = self._row_to_topic(r)
                tid = t["id"]
                stats = self._conn.execute(
                    "SELECT COUNT(*) AS total, "
                    "SUM(CASE WHEN stage IN ('explained','applied','mastered') THEN 1 ELSE 0 END) AS learned, "
                    "SUM(CASE WHEN stage = 'mastered' THEN 1 ELSE 0 END) AS mastered, "
                    "SUM(CASE WHEN next_review_at IS NOT NULL AND next_review_at <= ? THEN 1 ELSE 0 END) AS due_count "
                    "FROM concepts WHERE topic_id = ?",
                    (now_iso, tid),
                ).fetchone()
                t["stats"] = {
                    "total_concepts": int(stats["total"] or 0),
                    "learned_concepts": int(stats["learned"] or 0),
                    "mastered_concepts": int(stats["mastered"] or 0),
                    "due_reviews": int(stats["due_count"] or 0),
                }
                t["dimension_scores"] = self.get_topic_dimension_rollup(tid)
                result.append(t)
            return result

    def get_topic(self, topic_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM topics WHERE id = ? OR slug = ?", (topic_id, topic_id)
            ).fetchone()
            if not row:
                return None
            return self._row_to_topic(row)

    def get_topic_detail(self, topic_id: str) -> dict[str, Any] | None:
        with self._lock:
            topic = self.get_topic(topic_id)
            if not topic:
                return None
            tid = topic["id"]
            topic["prerequisites"] = self.list_prerequisites(tid)
            topic["concepts"] = self.list_concepts(tid)
            topic["dimension_scores"] = self.get_topic_dimension_rollup(tid)
            topic["misconceptions"] = self.list_misconceptions(tid)
            topic["unresolved_questions"] = self.list_unresolved_questions(tid)
            topic["widgets"] = self.list_widgets(tid)
            topic["recent_audits"] = self.list_audits(tid, limit=15)
            return topic

    def create_topic(
        self,
        *,
        slug: str,
        title: str,
        domain: str,
        characteristics: list[str],
        description: str = "",
        difficulty: str = "beginner",
        source_status: str = "ai_draft_unverified",
        reference_docs: list[dict[str, Any]] | None = None,
        capstone_questions: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            now = iso_utc(utc_now())
            tid = _new_id("topic")
            weights = compute_dimension_weights(characteristics)
            # Ensure unique slug
            base_slug = slug or tid
            cand = base_slug
            idx = 2
            while self._conn.execute("SELECT 1 FROM topics WHERE slug=?", (cand,)).fetchone():
                cand = f"{base_slug}-{idx}"
                idx += 1

            self._conn.execute(
                """
                INSERT INTO topics(
                    id, slug, title, domain, characteristics_json, dimension_weights_json,
                    description, difficulty, source_status, reference_docs_json,
                    capstone_questions_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tid,
                    cand,
                    title,
                    domain,
                    _jdump(characteristics),
                    _jdump(weights),
                    description,
                    difficulty,
                    source_status,
                    _jdump(reference_docs or []),
                    _jdump(capstone_questions or []),
                    now,
                    now,
                ),
            )
            for dim in ALL_DIMENSIONS:
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO dimension_scores(
                        topic_id, concept_id, dimension, score, evidence_quote, reasoning, source, updated_at
                    ) VALUES (?, '', ?, 0, '', '', 'initial', ?)
                    """,
                    (tid, dim, now),
                )
            self._conn.commit()
            return self.get_topic(tid)  # type: ignore[return-value]

    def update_topic(self, topic_id: str, fields: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            topic = self.get_topic(topic_id)
            if not topic:
                return None
            tid = topic["id"]
            allowed = {
                "title",
                "domain",
                "description",
                "difficulty",
                "source_status",
            }
            sets = []
            params: list[Any] = []
            for k, v in fields.items():
                if k in allowed and v is not None:
                    sets.append(f"{k} = ?")
                    params.append(v)
            if "characteristics" in fields and fields["characteristics"] is not None:
                chars = list(fields["characteristics"])
                sets.append("characteristics_json = ?")
                params.append(_jdump(chars))
                sets.append("dimension_weights_json = ?")
                params.append(_jdump(compute_dimension_weights(chars)))
            if "reference_docs" in fields and fields["reference_docs"] is not None:
                sets.append("reference_docs_json = ?")
                params.append(_jdump(fields["reference_docs"]))
            if "capstone_questions" in fields and fields["capstone_questions"] is not None:
                sets.append("capstone_questions_json = ?")
                params.append(_jdump(fields["capstone_questions"]))
            if sets:
                sets.append("updated_at = ?")
                params.append(iso_utc(utc_now()))
                params.append(tid)
                self._conn.execute(
                    f"UPDATE topics SET {', '.join(sets)} WHERE id = ?", params
                )
                self._conn.commit()
            return self.get_topic(tid)

    def delete_topic(self, topic_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM topics WHERE id = ?", (topic_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def _row_to_topic(self, r: sqlite3.Row) -> dict[str, Any]:
        chars = _jload(r["characteristics_json"], [])
        weights = _jload(r["dimension_weights_json"], {}) or compute_dimension_weights(chars)
        return {
            "id": r["id"],
            "slug": r["slug"],
            "title": r["title"],
            "domain": r["domain"],
            "characteristics": chars,
            "dimension_weights": weights,
            "description": r["description"],
            "difficulty": r["difficulty"],
            "source_status": r["source_status"],
            "reference_docs": _jload(r["reference_docs_json"], []),
            "capstone_questions": _jload(r["capstone_questions_json"], []),
            "obsidian_folder": str(r["obsidian_folder"] or ""),
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }

    def set_topic_obsidian_folder(self, topic_id: str, folder: str) -> None:
        with self._lock:
            self._conn.execute(
                "UPDATE topics SET obsidian_folder=? WHERE id=?",
                (str(folder or ""), topic_id),
            )
            self._conn.commit()

    # ---------------- prerequisites ----------------
    def add_prerequisite(
        self,
        topic_id: str,
        title: str,
        description: str = "",
        status: str = "unknown",
        order_idx: int = 0,
    ) -> dict[str, Any]:
        with self._lock:
            pid = _new_id("pre")
            self._conn.execute(
                "INSERT INTO prerequisites(id, topic_id, title, description, status, diagnostic_note, order_idx) "
                "VALUES (?, ?, ?, ?, ?, '', ?)",
                (pid, topic_id, title, description, status, order_idx),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM prerequisites WHERE id=?", (pid,)).fetchone()
            return dict(row)

    def list_prerequisites(self, topic_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM prerequisites WHERE topic_id=? ORDER BY order_idx ASC, id ASC",
                (topic_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def update_prerequisite(
        self, prereq_id: str, status: str, diagnostic_note: str | None = None
    ) -> dict[str, Any] | None:
        with self._lock:
            if diagnostic_note is not None:
                self._conn.execute(
                    "UPDATE prerequisites SET status=?, diagnostic_note=? WHERE id=?",
                    (status, diagnostic_note, prereq_id),
                )
            else:
                self._conn.execute(
                    "UPDATE prerequisites SET status=? WHERE id=?",
                    (status, prereq_id),
                )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM prerequisites WHERE id=?", (prereq_id,)
            ).fetchone()
            return dict(row) if row else None

    # ---------------- concepts ----------------
    def add_concept(
        self,
        *,
        topic_id: str,
        title: str,
        chapter_num: int = 1,
        chapter_title: str = "",
        order_idx: int | None = None,
        slug: str = "",
        summary: str = "",
        analogy: str = "",
        core_mechanisms: list[str] | None = None,
        scope_exclusions: list[str] | None = None,
        context_links: list[str] | None = None,
        practical_applications: list[str] | None = None,
        common_misconceptions: list[str] | None = None,
        learning_objectives: list[str] | None = None,
        depends_on: list[str] | None = None,
        reference_hint: str = "",
        blueprint_status: str = "",
        difficulty: str = "beginner",
        source_status: str = "ai_draft_unverified",
        parent_concept_id: str | None = None,
        depth: int = 0,
    ) -> dict[str, Any]:
        with self._lock:
            cid = _new_id("con")
            now = iso_utc(utc_now())
            if order_idx is None:
                if parent_concept_id:
                    cnt_row = self._conn.execute(
                        "SELECT COUNT(*) AS cnt FROM concepts WHERE parent_concept_id=?",
                        (parent_concept_id,),
                    ).fetchone()
                else:
                    cnt_row = self._conn.execute(
                        "SELECT COUNT(*) AS cnt FROM concepts WHERE topic_id=? AND parent_concept_id IS NULL",
                        (topic_id,),
                    ).fetchone()
                eff_order_idx = int(cnt_row["cnt"] or 0) if cnt_row else 0
            else:
                eff_order_idx = int(order_idx)

            self._conn.execute(
                """
                INSERT INTO concepts(
                    id, topic_id, parent_concept_id, depth, slug, chapter_num, chapter_title,
                    order_idx, title, summary, analogy, core_mechanisms_json,
                    scope_exclusions_json, context_links_json,
                    practical_applications_json, common_misconceptions_json,
                    learning_objectives_json, depends_on_json, reference_hint, blueprint_status, stage,
                    difficulty, srs_step, srs_interval_days, feynman_note, source_status, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'unread', ?, 0, 1, '', ?, ?)
                """,
                (
                    cid,
                    topic_id,
                    parent_concept_id,
                    max(0, int(depth)),
                    slug or cid,
                    chapter_num,
                    chapter_title,
                    eff_order_idx,
                    title,
                    summary,
                    analogy,
                    _jdump(core_mechanisms or []),
                    _jdump(scope_exclusions or []),
                    _jdump(context_links or []),
                    _jdump(practical_applications or []),
                    _jdump(common_misconceptions or []),
                    _jdump(learning_objectives or []),
                    _jdump(depends_on or []),
                    reference_hint,
                    blueprint_status,
                    difficulty,
                    source_status,
                    now,
                ),
            )
            for dim in ALL_DIMENSIONS:
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO dimension_scores(
                        topic_id, concept_id, dimension, score, evidence_quote, reasoning, source, updated_at
                    ) VALUES (?, ?, ?, 0, '', '', 'initial', ?)
                    """,
                    (topic_id, cid, dim, now),
                )
            self._conn.commit()
            return self.get_concept(cid)  # type: ignore[return-value]

    def spawn_subunit(
        self,
        parent_concept_id: str,
        *,
        title: str,
        summary: str = "",
        reason: str = "",
        source_status: str = "ai_draft_unverified",
    ) -> dict[str, Any]:
        """Recursively spawn a first-class uniform child unit under any unit (unbounded depth)."""
        with self._lock:
            parent = self.get_concept(parent_concept_id)
            if not parent:
                raise KeyError(f"Parent concept not found: {parent_concept_id}")

            # Count existing siblings for stable ordering
            sib_row = self._conn.execute(
                "SELECT COUNT(*) AS cnt FROM concepts WHERE parent_concept_id=?",
                (parent_concept_id,),
            ).fetchone()
            sib_count = int(sib_row["cnt"] or 0) if sib_row else 0

            raw_title = " ".join(title.strip().split())
            overflow_context = ""
            if len(raw_title) > 140:
                short_title = raw_title[:139].rstrip() + "…"
                overflow_context = f"原始摘錄：{raw_title}"
            else:
                short_title = raw_title

            reason_parts = [p for p in (overflow_context, reason.strip()) if p]
            combined_reason = "｜".join(reason_parts)

            eff_summary = summary.strip() or (
                f"從《{parent['title'][:80]}》延伸展開的獨立單元"
                + (f"：{combined_reason}" if combined_reason else "")
            )
            child = self.add_concept(
                topic_id=parent["topic_id"],
                parent_concept_id=parent["id"],
                depth=int(parent.get("depth") or 0) + 1,
                chapter_num=int(parent["chapter_num"]),
                chapter_title=str(parent["chapter_title"]),
                order_idx=sib_count,
                title=short_title,
                summary=eff_summary[:2000],
                difficulty=str(parent["difficulty"]),
                source_status=source_status,
            )

            # Link parent -> depends_on child so the dependency graph stays accurate
            deps = list(parent.get("depends_on") or [])
            if child["id"] not in deps:
                deps.append(child["id"])
                self.update_concept(parent["id"], {"depends_on": deps})

            return child

    def delete_concept(self, concept_id: str) -> bool:
        """Delete a unit (cascades to descendants via FK and cleans parent depends_on)."""
        with self._lock:
            target = self.get_concept(concept_id)
            if not target:
                return False
            parent_id = target.get("parent_concept_id")
            if parent_id:
                parent = self.get_concept(parent_id)
                if parent:
                    deps = [d for d in (parent.get("depends_on") or []) if d != concept_id]
                    self.update_concept(parent_id, {"depends_on": deps})
            cur = self._conn.execute("DELETE FROM concepts WHERE id=?", (concept_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def move_concept(
        self,
        concept_id: str,
        *,
        parent_concept_id: str | None = None,
        position: str = "inside",
        anchor_concept_id: str | None = None,
    ) -> dict[str, Any]:
        """Dynamically reparent and/or reorder any Learning Unit (and its subtree) safely."""
        with self._lock:
            target = self.get_concept(concept_id)
            if not target:
                raise KeyError(f"Concept not found: {concept_id}")

            if position not in ("inside", "before", "after"):
                raise ValueError(f"Invalid move position: {position}")

            topic_id = str(target["topic_id"])
            rows = self._conn.execute(
                "SELECT id, parent_concept_id, order_idx, chapter_num, chapter_title, depends_on_json "
                "FROM concepts WHERE topic_id=?",
                (topic_id,),
            ).fetchall()
            row_by_id = {str(r["id"]): dict(r) for r in rows}

            def _eff_parent(cid: str) -> str | None:
                raw_pid = row_by_id[cid].get("parent_concept_id")
                pid = str(raw_pid) if raw_pid else None
                return pid if (pid and pid in row_by_id) else None

            children_map: dict[str | None, list[str]] = {}
            for cid in row_by_id:
                children_map.setdefault(_eff_parent(cid), []).append(cid)

            for pid_key, cids in children_map.items():
                if pid_key is None:
                    cids.sort(
                        key=lambda x: (
                            int(row_by_id[x]["order_idx"]),
                            int(row_by_id[x]["chapter_num"]),
                            x,
                        )
                    )
                else:
                    cids.sort(key=lambda x: (int(row_by_id[x]["order_idx"]), x))

            # Collect full subtree of concept_id to prevent cycles
            subtree_ids: set[str] = set()
            stack = [concept_id]
            while stack:
                cur_id = stack.pop()
                if cur_id in subtree_ids:
                    continue
                subtree_ids.add(cur_id)
                stack.extend(children_map.get(cur_id, []))

            norm_anchor = anchor_concept_id.strip() if anchor_concept_id else None
            if position in ("before", "after"):
                if not norm_anchor:
                    raise ValueError("指定 before/after 時必須提供對齊目標單元")
                if norm_anchor not in row_by_id:
                    raise ValueError("對齊目標單元不存在或不在同一主題")
                if norm_anchor == concept_id:
                    return target
                if norm_anchor in subtree_ids:
                    raise ValueError("不可將學習單元移至自身子孫單元旁")
                new_parent_id = _eff_parent(norm_anchor)
            else:
                norm_parent = parent_concept_id.strip() if parent_concept_id else None
                new_parent_id = norm_parent or None
                if new_parent_id is not None and new_parent_id not in row_by_id:
                    other = self.get_concept(new_parent_id)
                    if other is not None:
                        raise ValueError("不可跨主題移動學習單元")
                    raise KeyError(f"Target parent not found: {new_parent_id}")

            if new_parent_id is not None and new_parent_id in subtree_ids:
                raise ValueError("不可將學習單元移至自己或自己的子孫單元底下")

            old_parent_id = _eff_parent(concept_id)
            old_siblings = [cid for cid in children_map.get(old_parent_id, []) if cid != concept_id]
            if new_parent_id == old_parent_id:
                new_siblings = list(old_siblings)
            else:
                new_siblings = [
                    cid for cid in children_map.get(new_parent_id, []) if cid != concept_id
                ]

            if position in ("before", "after") and norm_anchor in new_siblings:
                idx = new_siblings.index(norm_anchor)
                ins_idx = idx if position == "before" else idx + 1
                new_siblings.insert(ins_idx, concept_id)
            else:
                new_siblings.append(concept_id)

            now = iso_utc(utc_now())

            # 1. Update parent_concept_id on moved unit
            self._conn.execute(
                "UPDATE concepts SET parent_concept_id=?, updated_at=? WHERE id=?",
                (new_parent_id, now, concept_id),
            )
            row_by_id[concept_id]["parent_concept_id"] = new_parent_id

            # 2. Compact sibling order_idx on old & new parent groups
            if old_parent_id != new_parent_id:
                for idx, sib_id in enumerate(old_siblings):
                    self._conn.execute(
                        "UPDATE concepts SET order_idx=? WHERE id=?",
                        (idx, sib_id),
                    )
            for idx, sib_id in enumerate(new_siblings):
                self._conn.execute(
                    "UPDATE concepts SET order_idx=? WHERE id=?",
                    (idx, sib_id),
                )

            # 3. Sync parent depends_on references when parent changes
            if old_parent_id != new_parent_id:
                if old_parent_id is not None and old_parent_id in row_by_id:
                    old_deps = [
                        d
                        for d in _jload(row_by_id[old_parent_id].get("depends_on_json"), [])
                        if d != concept_id
                    ]
                    self._conn.execute(
                        "UPDATE concepts SET depends_on_json=?, updated_at=? WHERE id=?",
                        (_jdump(old_deps), now, old_parent_id),
                    )
                if new_parent_id is not None and new_parent_id in row_by_id:
                    new_deps = list(_jload(row_by_id[new_parent_id].get("depends_on_json"), []))
                    if concept_id not in new_deps:
                        new_deps.append(concept_id)
                        self._conn.execute(
                            "UPDATE concepts SET depends_on_json=?, updated_at=? WHERE id=?",
                            (_jdump(new_deps), now, new_parent_id),
                        )

            # 4. Compute new_depth by walking ancestors of new_parent_id & cascade to subtree
            parent_depth = -1
            walk_cur = new_parent_id
            walk_seen: set[str] = set()
            while walk_cur and walk_cur in row_by_id and walk_cur not in walk_seen:
                walk_seen.add(walk_cur)
                parent_depth += 1
                walk_cur = _eff_parent(walk_cur)
            # Note: if new_parent_id is None, parent_depth == -1 -> new_depth == 0.
            # If new_parent_id is a root (depth 0), loop runs once -> parent_depth == 0 -> new_depth == 1.
            new_depth = parent_depth + 1

            inherit_ch = new_parent_id is not None and new_parent_id in row_by_id
            new_ch_num = int(row_by_id[new_parent_id]["chapter_num"]) if inherit_ch else None
            new_ch_title = str(row_by_id[new_parent_id]["chapter_title"]) if inherit_ch else None

            def _update_subtree(nid: str, d: int) -> None:
                if inherit_ch:
                    self._conn.execute(
                        "UPDATE concepts SET depth=?, chapter_num=?, chapter_title=? WHERE id=?",
                        (d, new_ch_num, new_ch_title, nid),
                    )
                else:
                    self._conn.execute(
                        "UPDATE concepts SET depth=? WHERE id=?",
                        (d, nid),
                    )
                for child_id in children_map.get(nid, []):
                    _update_subtree(child_id, d + 1)

            _update_subtree(concept_id, new_depth)
            self._conn.commit()
            return self.get_concept(concept_id)  # type: ignore[return-value]

    def get_subunits_with_context(
        self, topic_id: str, root_concept_id: str | None = None
    ) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        """Collect all descendant subunits under `root_concept_id` (or all units in `topic_id`)
        along with lightweight note/dialogue cues for AI content-and-depth reorganization.
        """
        with self._lock:
            if not self.get_topic(topic_id):
                raise KeyError(f"Topic not found: {topic_id}")

            ordered = self.list_concepts(topic_id)
            by_id = {str(c["id"]): c for c in ordered}

            root_unit: dict[str, Any] | None = None
            if root_concept_id is not None:
                root_unit = by_id.get(root_concept_id)
                if not root_unit:
                    raise KeyError(f"Concept not found: {root_concept_id}")

                children_map: dict[str | None, list[dict[str, Any]]] = {}
                for c in ordered:
                    pid = c["parent_concept_id"]
                    eff_pid = str(pid) if (pid and str(pid) in by_id) else None
                    children_map.setdefault(eff_pid, []).append(c)

                subunits: list[dict[str, Any]] = []
                visited = {root_concept_id}

                def _collect(pid: str) -> None:
                    for kid in children_map.get(pid, []):
                        kid_id = str(kid["id"])
                        if kid_id in visited:
                            continue
                        visited.add(kid_id)
                        subunits.append(dict(kid))
                        _collect(kid_id)

                _collect(root_concept_id)
            else:
                subunits = [dict(c) for c in ordered]

            for u in subunits:
                hints: list[str] = []
                notes = u.get("feynman_notes") or []
                if notes:
                    note_titles = [
                        str(n.get("title") or "").strip()
                        for n in notes[:3]
                        if str(n.get("title") or "").strip()
                    ]
                    if note_titles:
                        hints.append("筆記：" + "、".join(note_titles))
                if not str(u.get("summary") or "").strip() and not (u.get("core_mechanisms") or []):
                    msg_rows = self._conn.execute(
                        "SELECT role, content FROM messages WHERE topic_id=? AND concept_id=? "
                        "ORDER BY created_at ASC LIMIT 2",
                        (topic_id, u["id"]),
                    ).fetchall()
                    snippets = [
                        re.sub(r"\s+", " ", str(m["content"] or "")).strip()[:120]
                        for m in msg_rows
                        if str(m["content"] or "").strip()
                    ]
                    if snippets:
                        hints.append("對話線索：" + " / ".join(snippets))
                u["context_hint"] = "；".join(hints)[:260]

            return root_unit, subunits

    def apply_subunit_reorganization(
        self,
        *,
        topic_id: str,
        root_concept_id: str | None,
        proposed_items: list[dict[str, Any]],
        summary: str = "",
    ) -> dict[str, Any]:
        """Deterministically sanitize and atomically apply a proposed subunit hierarchy & order.

        Guarantees:
          * Zero unit loss (omitted units stay safely attached in relative order).
          * Strict subtree containment (no unit escapes `root_concept_id`'s subtree).
          * Mathematical cycle freedom (self-loops and multi-node cycles break to `root_concept_id`).
          * Full pre-change snapshot returned for 1-click Undo (`restore_subunit_layout`).
        """
        with self._lock:
            if not self.get_topic(topic_id):
                raise KeyError(f"Topic not found: {topic_id}")

            ordered = self.list_concepts(topic_id)
            by_id = {str(c["id"]): c for c in ordered}

            children_by_parent: dict[str | None, list[str]] = {}
            for c in ordered:
                cid = str(c["id"])
                raw_pid = c["parent_concept_id"]
                eff_pid = str(raw_pid) if (raw_pid and str(raw_pid) in by_id) else None
                children_by_parent.setdefault(eff_pid, []).append(cid)

            if root_concept_id is not None:
                if root_concept_id not in by_id:
                    raise KeyError(f"Concept not found: {root_concept_id}")
                target_ids: list[str] = []
                visited_collect = {root_concept_id}

                def _walk_desc(pid: str) -> None:
                    for kid_id in children_by_parent.get(pid, []):
                        if kid_id in visited_collect:
                            continue
                        visited_collect.add(kid_id)
                        target_ids.append(kid_id)
                        _walk_desc(kid_id)

                _walk_desc(root_concept_id)
                root_depth = int(by_id[root_concept_id]["depth"])
            else:
                target_ids = [str(c["id"]) for c in ordered]
                root_depth = -1

            if len(target_ids) < 2:
                return {
                    "summary": summary.strip() or "子單元少於 2 個，無需重排。",
                    "total_subunits": len(target_ids),
                    "changed_count": 0,
                    "reparented_count": 0,
                    "reordered_count": 0,
                    "changes": [],
                    "previous_layout": [],
                    "concepts": ordered,
                }

            target_set = set(target_ids)
            orig_index = {cid: idx for idx, cid in enumerate(target_ids)}

            old_parent_map: dict[str, str | None] = {}
            old_depth_map: dict[str, int] = {}
            old_pos_in_parent: dict[str, int] = {}
            for pid_key, sibs in children_by_parent.items():
                for pos, sib_id in enumerate(sibs):
                    if sib_id in target_set:
                        old_parent_map[sib_id] = pid_key
                        old_depth_map[sib_id] = int(by_id[sib_id]["depth"])
                        old_pos_in_parent[sib_id] = pos

            snapshot_ids = ([root_concept_id] if root_concept_id else []) + target_ids
            previous_layout: list[dict[str, Any]] = []
            for sid in snapshot_ids:
                node = by_id[sid]
                raw_pid = node["parent_concept_id"]
                eff_pid = str(raw_pid) if (raw_pid and str(raw_pid) in by_id) else None
                previous_layout.append(
                    {
                        "id": sid,
                        "parent_concept_id": eff_pid,
                        "order_idx": int(node["order_idx"]),
                        "depth": int(node["depth"]),
                        "chapter_num": int(node["chapter_num"]),
                        "chapter_title": str(node["chapter_title"]),
                        "depends_on": list(node.get("depends_on") or []),
                    }
                )

            seen_proposed: set[str] = set()
            new_parent_map: dict[str, str | None] = {}
            sort_key_map: dict[str, tuple[int, int, int]] = {}

            for list_idx, raw in enumerate(proposed_items):
                if not isinstance(raw, dict):
                    continue
                cid = str(raw.get("id") or "").strip()
                if not cid or cid not in target_set or cid in seen_proposed:
                    continue
                seen_proposed.add(cid)

                raw_pid = raw.get("parent_id")
                pid_str = str(raw_pid).strip() if raw_pid is not None else ""
                if (
                    not pid_str
                    or pid_str.upper() in ("ROOT", "TOPIC_ROOT", "NONE", "NULL")
                    or pid_str == root_concept_id
                    or pid_str == cid
                    or pid_str not in target_set
                ):
                    norm_pid = root_concept_id
                else:
                    norm_pid = pid_str

                try:
                    ord_val = int(raw.get("order", list_idx))
                except (TypeError, ValueError):
                    ord_val = list_idx

                new_parent_map[cid] = norm_pid
                sort_key_map[cid] = (0, ord_val, list_idx)

            for cid in target_ids:
                if cid in seen_proposed:
                    continue
                fallback_pid = old_parent_map.get(cid)
                if fallback_pid != root_concept_id and fallback_pid not in target_set:
                    fallback_pid = root_concept_id
                new_parent_map[cid] = fallback_pid
                sort_key_map[cid] = (1, orig_index[cid], orig_index[cid])

            # Break any cycles so every node reaches `root_concept_id` cleanly
            for cid in target_ids:
                cur = new_parent_map[cid]
                chain = {cid}
                while cur != root_concept_id:
                    if cur is None or cur in chain or cur not in target_set:
                        new_parent_map[cid] = root_concept_id
                        break
                    chain.add(cur)
                    cur = new_parent_map[cur]

            new_children_map: dict[str | None, list[str]] = {}
            for cid in target_ids:
                new_children_map.setdefault(new_parent_map[cid], []).append(cid)
            for kids in new_children_map.values():
                kids.sort(key=lambda x: (sort_key_map[x], orig_index[x]))

            new_depth_map: dict[str, int] = {}
            new_pos_in_parent: dict[str, int] = {}
            now = iso_utc(utc_now())

            root_ch_num = int(by_id[root_concept_id]["chapter_num"]) if root_concept_id else None
            root_ch_title = (
                str(by_id[root_concept_id]["chapter_title"]) if root_concept_id else None
            )

            if root_concept_id is not None:
                root_old_deps = list(by_id[root_concept_id].get("depends_on") or [])
                root_kept_deps = [d for d in root_old_deps if d not in target_set]
                root_kids = new_children_map.get(root_concept_id, [])
                root_new_deps = root_kept_deps + [
                    k for k in root_kids if k not in root_kept_deps
                ]
                self._conn.execute(
                    "UPDATE concepts SET depends_on_json=? WHERE id=?",
                    (_jdump(root_new_deps), root_concept_id),
                )

            def _apply_level(
                pid: str | None,
                p_depth: int,
                inh_ch_num: int | None,
                inh_ch_title: str | None,
            ) -> None:
                kids = new_children_map.get(pid, [])
                for idx, cid in enumerate(kids):
                    d = p_depth + 1
                    new_depth_map[cid] = d
                    new_pos_in_parent[cid] = idx
                    if pid is None:
                        eff_ch_num = idx + 1
                        eff_ch_title = str(
                            by_id[cid]["chapter_title"] or by_id[cid]["title"]
                        )
                    else:
                        eff_ch_num = (
                            inh_ch_num
                            if inh_ch_num is not None
                            else int(by_id[cid]["chapter_num"])
                        )
                        eff_ch_title = (
                            inh_ch_title
                            if inh_ch_title is not None
                            else str(by_id[cid]["chapter_title"])
                        )

                    old_deps = list(by_id[cid].get("depends_on") or [])
                    kept_deps = [dep for dep in old_deps if dep not in target_set]
                    direct_kids = new_children_map.get(cid, [])
                    merged_deps = kept_deps + [
                        k for k in direct_kids if k not in kept_deps
                    ]

                    self._conn.execute(
                        """
                        UPDATE concepts
                        SET parent_concept_id=?, order_idx=?, depth=?,
                            chapter_num=?, chapter_title=?, depends_on_json=?
                        WHERE id=?
                        """,
                        (
                            pid,
                            idx,
                            d,
                            eff_ch_num,
                            eff_ch_title,
                            _jdump(merged_deps),
                            cid,
                        ),
                    )
                    _apply_level(cid, d, eff_ch_num, eff_ch_title)

            _apply_level(root_concept_id, root_depth, root_ch_num, root_ch_title)

            reparented_count = 0
            reordered_count = 0
            changes: list[dict[str, Any]] = []
            for cid in target_ids:
                p_changed = new_parent_map[cid] != old_parent_map.get(cid)
                d_changed = new_depth_map[cid] != old_depth_map.get(cid)
                o_changed = new_pos_in_parent[cid] != old_pos_in_parent.get(cid)
                if p_changed:
                    reparented_count += 1
                elif o_changed:
                    reordered_count += 1
                if p_changed or d_changed or o_changed:
                    self._conn.execute(
                        "UPDATE concepts SET updated_at=? WHERE id=?", (now, cid)
                    )
                    changes.append(
                        {
                            "id": cid,
                            "title": by_id[cid]["title"],
                            "old_parent_id": old_parent_map.get(cid),
                            "new_parent_id": new_parent_map[cid],
                            "old_depth": old_depth_map.get(cid, 0),
                            "new_depth": new_depth_map[cid],
                            "old_order_idx": old_pos_in_parent.get(cid, 0),
                            "new_order_idx": new_pos_in_parent[cid],
                        }
                    )

            self._conn.commit()
            return {
                "summary": summary.strip()
                or (
                    f"已依內容關聯與概念深度重排 {len(target_ids)} 個子單元。"
                    if changes
                    else "目前子單元的階層深度與先後順序已是最佳結構，無需變動。"
                ),
                "total_subunits": len(target_ids),
                "changed_count": len(changes),
                "reparented_count": reparented_count,
                "reordered_count": reordered_count,
                "changes": changes,
                "previous_layout": previous_layout if changes else [],
                "concepts": self.list_concepts(topic_id),
            }

    def restore_subunit_layout(
        self, topic_id: str, snapshot: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Atomically restore a pre-reorganization subunit layout snapshot (1-click Undo)."""
        with self._lock:
            if not self.get_topic(topic_id):
                raise KeyError(f"Topic not found: {topic_id}")

            rows = self._conn.execute(
                "SELECT id, parent_concept_id FROM concepts WHERE topic_id=?",
                (topic_id,),
            ).fetchall()
            parent_graph = {str(r["id"]): (str(r["parent_concept_id"]) if r["parent_concept_id"] else None) for r in rows}
            valid_ids = set(parent_graph.keys())

            staged: list[dict[str, Any]] = []
            for item in snapshot:
                cid = str(item.get("id") or "").strip()
                if cid not in valid_ids:
                    continue
                raw_pid = item.get("parent_concept_id")
                pid = str(raw_pid).strip() if raw_pid else None
                if pid == cid or (pid is not None and pid not in valid_ids):
                    pid = None
                parent_graph[cid] = pid
                staged.append({**item, "id": cid, "parent_concept_id": pid})

            # Guard against any cycle in the restored graph
            for item in staged:
                cid = item["id"]
                cur = parent_graph.get(cid)
                seen = {cid}
                while cur is not None:
                    if cur in seen or cur not in valid_ids:
                        parent_graph[cid] = None
                        item["parent_concept_id"] = None
                        break
                    seen.add(cur)
                    cur = parent_graph.get(cur)

            now = iso_utc(utc_now())
            for item in staged:
                deps = [
                    str(d)
                    for d in (item.get("depends_on") or [])
                    if str(d) in valid_ids and str(d) != item["id"]
                ]
                self._conn.execute(
                    """
                    UPDATE concepts
                    SET parent_concept_id=?, order_idx=?, depth=?,
                        chapter_num=?, chapter_title=?, depends_on_json=?, updated_at=?
                    WHERE id=? AND topic_id=?
                    """,
                    (
                        item["parent_concept_id"],
                        int(item.get("order_idx") or 0),
                        max(0, int(item.get("depth") or 0)),
                        max(1, int(item.get("chapter_num") or 1)),
                        str(item.get("chapter_title") or ""),
                        _jdump(deps),
                        now,
                        item["id"],
                        topic_id,
                    ),
                )
            self._conn.commit()
            return self.list_concepts(topic_id)

    def get_concept(self, concept_id: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute(
                "SELECT * FROM concepts WHERE id = ?", (concept_id,)
            ).fetchone()
            if not r:
                return None
            return self._row_to_concept(r)

    def list_concepts(self, topic_id: str) -> list[dict[str, Any]]:
        """Return all Learning Units for a topic in deterministic Pre-order Tree Traversal (DFS)."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM concepts WHERE topic_id=? ORDER BY order_idx ASC, chapter_num ASC, id ASC",
                (topic_id,),
            ).fetchall()
            items = [self._row_to_concept(r) for r in rows]
            if not items:
                return []

            id_set = {c["id"] for c in items}
            by_parent: dict[str | None, list[dict[str, Any]]] = {}
            for c in items:
                pid = c["parent_concept_id"]
                eff_pid = pid if (pid and pid in id_set) else None
                by_parent.setdefault(eff_pid, []).append(c)

            ordered: list[dict[str, Any]] = []
            visited: set[str] = set()

            def _walk(parent_id: str | None, expected_depth: int) -> None:
                children = by_parent.get(parent_id, [])
                if parent_id is None:
                    children.sort(
                        key=lambda x: (int(x["order_idx"]), int(x["chapter_num"]), str(x["id"]))
                    )
                else:
                    children.sort(key=lambda x: (int(x["order_idx"]), str(x["id"])))
                for node in children:
                    nid = str(node["id"])
                    if nid in visited:
                        continue
                    visited.add(nid)
                    node["depth"] = expected_depth
                    ordered.append(node)
                    _walk(nid, expected_depth + 1)

            _walk(None, 0)
            for c in items:
                if c["id"] not in visited:
                    ordered.append(c)
            return ordered

    def update_concept(self, concept_id: str, fields: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            c = self.get_concept(concept_id)
            if not c:
                return None
            plain_fields = {
                "title",
                "summary",
                "analogy",
                "stage",
                "difficulty",
                "source_status",
                "chapter_title",
                "reference_hint",
                "blueprint_status",
                "explain_article",
            }
            json_fields = {
                "core_mechanisms": "core_mechanisms_json",
                "scope_exclusions": "scope_exclusions_json",
                "context_links": "context_links_json",
                "practical_applications": "practical_applications_json",
                "common_misconceptions": "common_misconceptions_json",
                "learning_objectives": "learning_objectives_json",
                "depends_on": "depends_on_json",
            }
            sets = []
            params: list[Any] = []
            for k, v in fields.items():
                if v is None:
                    continue
                if k in plain_fields:
                    sets.append(f"{k} = ?")
                    params.append(v)
                    if k == "explain_article":
                        sets.append("explain_updated_at = ?")
                        params.append(iso_utc(utc_now()))
                elif k in json_fields:
                    sets.append(f"{json_fields[k]} = ?")
                    params.append(_jdump(v))

            if fields.get("feynman_notes") is not None:
                norm_notes = _normalize_feynman_notes(fields["feynman_notes"])
                sets.append("feynman_notes_json = ?")
                params.append(_jdump(norm_notes))
                sets.append("feynman_note = ?")
                params.append(_compose_legacy_feynman_note(norm_notes))
            elif fields.get("feynman_note") is not None:
                raw_single = str(fields["feynman_note"])
                sets.append("feynman_note = ?")
                params.append(raw_single)
                now_ts = iso_utc(utc_now())
                if raw_single.strip():
                    wrapped = [
                        {
                            "id": _new_id("fnote"),
                            "title": _derive_note_title("", raw_single, 1),
                            "content": raw_single,
                            "created_at": now_ts,
                            "updated_at": now_ts,
                        }
                    ]
                    sets.append("feynman_notes_json = ?")
                    params.append(_jdump(wrapped))
                else:
                    sets.append("feynman_notes_json = ?")
                    params.append("[]")

            # If a concept moves to explained/applied/mastered and has no next_review_at yet, schedule Day 1!
            new_stage = fields.get("stage")
            if (
                new_stage in ("understood", "explained", "applied", "mastered")
                and not c.get("next_review_at")
            ):
                _, iv, next_at = compute_next_review(0, 1, 2)
                sets.append("srs_step = ?")
                params.append(0)
                sets.append("srs_interval_days = ?")
                params.append(iv)
                sets.append("next_review_at = ?")
                params.append(next_at)

            if sets:
                sets.append("updated_at = ?")
                params.append(iso_utc(utc_now()))
                params.append(concept_id)
                self._conn.execute(
                    f"UPDATE concepts SET {', '.join(sets)} WHERE id = ?", params
                )
                self._conn.commit()
            return self.get_concept(concept_id)

    def add_feynman_note(
        self, concept_id: str, title: str, content: str
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        with self._lock:
            c = self.get_concept(concept_id)
            if not c:
                raise KeyError(concept_id)
            notes = list(c.get("feynman_notes") or [])
            now_ts = iso_utc(utc_now())
            new_note = {
                "id": _new_id("fnote"),
                "title": _derive_note_title(title, content, len(notes) + 1),
                "content": content,
                "created_at": now_ts,
                "updated_at": now_ts,
            }
            notes.append(new_note)
            updated = self.update_concept(concept_id, {"feynman_notes": notes})
            assert updated is not None
            return new_note, updated

    def update_feynman_note(
        self,
        concept_id: str,
        note_id: str,
        title: str | None = None,
        content: str | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        with self._lock:
            c = self.get_concept(concept_id)
            if not c:
                raise KeyError(concept_id)
            notes = list(c.get("feynman_notes") or [])
            now_ts = iso_utc(utc_now())
            target_note: dict[str, Any] | None = None
            for idx, n in enumerate(notes, start=1):
                if n.get("id") == note_id:
                    next_content = content if content is not None else str(n.get("content") or "")
                    next_title_raw = title if title is not None else str(n.get("title") or "")
                    n["content"] = next_content
                    n["title"] = _derive_note_title(next_title_raw, next_content, idx)
                    n["updated_at"] = now_ts
                    target_note = dict(n)
                    break
            if target_note is None:
                raise KeyError(note_id)
            updated = self.update_concept(concept_id, {"feynman_notes": notes})
            assert updated is not None
            return target_note, updated

    def delete_feynman_note(self, concept_id: str, note_id: str) -> dict[str, Any]:
        with self._lock:
            c = self.get_concept(concept_id)
            if not c:
                raise KeyError(concept_id)
            notes = list(c.get("feynman_notes") or [])
            filtered = [n for n in notes if n.get("id") != note_id]
            if len(filtered) == len(notes):
                raise KeyError(note_id)
            updated = self.update_concept(concept_id, {"feynman_notes": filtered})
            assert updated is not None
            return updated

    def set_concept_explain_article(
        self, concept_id: str, content: str, *, updated_at: str = ""
    ) -> dict[str, Any] | None:
        with self._lock:
            now = updated_at or iso_utc(utc_now())
            self._conn.execute(
                "UPDATE concepts SET explain_article=?, explain_updated_at=?, updated_at=? WHERE id=?",
                (str(content or ""), now, iso_utc(utc_now()), concept_id),
            )
            self._conn.commit()
            return self.get_concept(concept_id)

    def set_concept_obsidian_meta(
        self,
        concept_id: str,
        *,
        note_path: str | None = None,
        mtime_ns: int | None = None,
    ) -> None:
        with self._lock:
            sets: list[str] = []
            params: list[Any] = []
            if note_path is not None:
                sets.append("obsidian_note_path = ?")
                params.append(str(note_path))
            if mtime_ns is not None:
                sets.append("obsidian_mtime_ns = ?")
                params.append(int(mtime_ns))
            if sets:
                params.append(concept_id)
                self._conn.execute(
                    f"UPDATE concepts SET {', '.join(sets)} WHERE id=?", params
                )
                self._conn.commit()

    def _row_to_concept(self, r: sqlite3.Row) -> dict[str, Any]:
        cid = r["id"]
        tid = r["topic_id"]
        scores = self.get_dimension_scores(tid, cid)
        now = utc_now()
        due_dt = parse_iso(r["next_review_at"])
        is_due = bool(due_dt is not None and due_dt <= now)
        return {
            "id": cid,
            "topic_id": tid,
            "parent_concept_id": r["parent_concept_id"],
            "depth": int(r["depth"] or 0),
            "slug": r["slug"],
            "chapter_num": r["chapter_num"],
            "chapter_title": r["chapter_title"],
            "order_idx": r["order_idx"],
            "title": r["title"],
            "summary": r["summary"],
            "analogy": r["analogy"],
            "core_mechanisms": _jload(r["core_mechanisms_json"], []),
            "scope_exclusions": _jload(r["scope_exclusions_json"], []),
            "context_links": _jload(r["context_links_json"], []),
            "practical_applications": _jload(r["practical_applications_json"], []),
            "common_misconceptions": _jload(r["common_misconceptions_json"], []),
            "learning_objectives": _jload(r["learning_objectives_json"], []),
            "depends_on": _jload(r["depends_on_json"], []),
            "reference_hint": r["reference_hint"],
            "blueprint_status": str(r["blueprint_status"] or ""),
            "stage": r["stage"],
            "difficulty": r["difficulty"],
            "srs_step": r["srs_step"],
            "srs_interval_days": r["srs_interval_days"],
            "next_review_at": r["next_review_at"],
            "last_reviewed_at": r["last_reviewed_at"],
            "is_due": is_due,
            "feynman_note": r["feynman_note"],
            "feynman_notes": _normalize_feynman_notes(_jload(r["feynman_notes_json"], [])),
            "explain_article": str(r["explain_article"] or ""),
            "explain_updated_at": str(r["explain_updated_at"] or ""),
            "obsidian_note_path": str(r["obsidian_note_path"] or ""),
            "obsidian_mtime_ns": int(r["obsidian_mtime_ns"] or 0),
            "source_status": r["source_status"],
            "dimension_scores": scores,
            "updated_at": r["updated_at"],
        }

    # ---------------- dimension scores (6 dims, 0-4) ----------------
    def get_dimension_scores(self, topic_id: str, concept_id: str = "") -> dict[str, dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM dimension_scores WHERE topic_id=? AND concept_id=?",
                (topic_id, concept_id),
            ).fetchall()
            out: dict[str, dict[str, Any]] = {}
            for dim in ALL_DIMENSIONS:
                out[dim] = {
                    "dimension": dim,
                    "label_en": DIMENSION_LABELS[dim]["en"],
                    "label_zh": DIMENSION_LABELS[dim]["zh"],
                    "score": 0,
                    "evidence_quote": "",
                    "reasoning": "",
                    "source": "initial",
                    "updated_at": "",
                }
            for r in rows:
                dim = str(r["dimension"])
                if dim in out:
                    out[dim].update(
                        {
                            "score": int(r["score"]),
                            "evidence_quote": r["evidence_quote"],
                            "reasoning": r["reasoning"],
                            "source": r["source"],
                            "updated_at": r["updated_at"],
                        }
                    )
            return out

    def get_topic_dimension_rollup(self, topic_id: str) -> dict[str, dict[str, Any]]:
        """Aggregate concept-level scores (or fall back to topic-level scores) + weighted mastery."""
        with self._lock:
            topic_scores = self.get_dimension_scores(topic_id, "")
            concept_rows = self._conn.execute(
                "SELECT concept_id, dimension, score FROM dimension_scores "
                "WHERE topic_id=? AND concept_id != ''",
                (topic_id,),
            ).fetchall()
            if not concept_rows:
                return topic_scores

            by_dim: dict[str, list[int]] = {d: [] for d in ALL_DIMENSIONS}
            for r in concept_rows:
                dim = str(r["dimension"])
                if dim in by_dim:
                    by_dim[dim].append(int(r["score"]))

            for dim in ALL_DIMENSIONS:
                vals = by_dim[dim]
                non_zero = [v for v in vals if v > 0]
                # Average across engaged concepts if any; keep topic manual override if higher
                avg_val = round(sum(vals) / len(vals), 2) if vals else 0.0
                active_avg = round(sum(non_zero) / len(non_zero), 2) if non_zero else 0.0
                base = topic_scores[dim]
                base["avg_all_concepts"] = avg_val
                base["avg_engaged_concepts"] = active_avg
                base["engaged_count"] = len(non_zero)
                base["total_concepts"] = len(vals)
                if base["source"] != "manual_override":
                    base["score"] = int(round(active_avg)) if non_zero else base["score"]
            return topic_scores

    def set_dimension_score(
        self,
        *,
        topic_id: str,
        concept_id: str,
        dimension: str,
        score: int,
        evidence_quote: str,
        reasoning: str,
        source: str,
    ) -> dict[str, Any]:
        with self._lock:
            now = iso_utc(utc_now())
            clamped = max(0, min(4, int(score)))
            self._conn.execute(
                """
                INSERT INTO dimension_scores(
                    topic_id, concept_id, dimension, score, evidence_quote, reasoning, source, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(topic_id, concept_id, dimension) DO UPDATE SET
                    score=excluded.score,
                    evidence_quote=excluded.evidence_quote,
                    reasoning=excluded.reasoning,
                    source=excluded.source,
                    updated_at=excluded.updated_at
                """,
                (topic_id, concept_id or "", dimension, clamped, evidence_quote, reasoning, source, now),
            )
            self._conn.commit()
            return self.get_dimension_scores(topic_id, concept_id or "")[dimension]

    # ---------------- deterministic SRS reviews (concept-level) ----------------
    def record_concept_review(
        self, concept_id: str, recall_score: int, note: str = ""
    ) -> dict[str, Any]:
        """Record an active-recall review and deterministically update SRS + Retention (0-4)."""
        with self._lock:
            c = self.get_concept(concept_id)
            if not c:
                raise KeyError(f"Concept not found: {concept_id}")
            now = utc_now()
            now_iso = iso_utc(now)
            prev_step = int(c["srs_step"])
            prev_interval = int(c["srs_interval_days"] or 1)
            last_dt = parse_iso(c.get("last_reviewed_at"))
            elapsed_days = (
                round(max(0.0, (now - last_dt).total_seconds() / 86400.0), 2)
                if last_dt
                else float(prev_interval)
            )
            new_step, new_interval, next_review_at = compute_next_review(
                prev_step, prev_interval, recall_score, now=now
            )
            log_id = _new_id("rev")
            self._conn.execute(
                """
                INSERT INTO review_logs(
                    id, topic_id, concept_id, recall_score, prev_step, new_step,
                    interval_days, elapsed_days, note, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    log_id,
                    c["topic_id"],
                    concept_id,
                    int(recall_score),
                    prev_step,
                    new_step,
                    prev_interval,
                    elapsed_days,
                    note[:400],
                    now_iso,
                ),
            )
            self._conn.execute(
                """
                UPDATE concepts
                SET srs_step=?, srs_interval_days=?, next_review_at=?, last_reviewed_at=?, updated_at=?
                WHERE id=?
                """,
                (new_step, new_interval, next_review_at, now_iso, now_iso, concept_id),
            )
            logs = self.list_review_logs(concept_id)
            retention_score = compute_retention_score(
                logs, next_review_at=next_review_at, interval_days=new_interval, now=now
            )
            self._conn.execute(
                """
                INSERT INTO dimension_scores(
                    topic_id, concept_id, dimension, score, evidence_quote, reasoning, source, updated_at
                ) VALUES (?, ?, 'retention', ?, ?, ?, 'srs_deterministic', ?)
                ON CONFLICT(topic_id, concept_id, dimension) DO UPDATE SET
                    score=excluded.score,
                    evidence_quote=excluded.evidence_quote,
                    reasoning=excluded.reasoning,
                    source='srs_deterministic',
                    updated_at=excluded.updated_at
                """,
                (
                    c["topic_id"],
                    concept_id,
                    retention_score,
                    f"複習回想評分 {recall_score}/4（第 {len(logs)} 次間隔複習）",
                    f"由系統確定性演算法計算：下次複習間隔 {new_interval} 天（Step {new_step}）",
                    now_iso,
                ),
            )
            self._conn.commit()
            return {
                "review_log_id": log_id,
                "concept_id": concept_id,
                "recall_score": recall_score,
                "prev_step": prev_step,
                "new_step": new_step,
                "interval_days": new_interval,
                "next_review_at": next_review_at,
                "retention_score": retention_score,
            }

    def list_review_logs(self, concept_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM review_logs WHERE concept_id=? ORDER BY created_at ASC",
                (concept_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def list_due_reviews(self, include_upcoming: bool = False) -> list[dict[str, Any]]:
        with self._lock:
            now_iso = iso_utc(utc_now())
            if include_upcoming:
                rows = self._conn.execute(
                    """
                    SELECT c.*, t.title AS topic_title, t.domain AS topic_domain
                    FROM concepts c
                    JOIN topics t ON t.id = c.topic_id
                    WHERE c.next_review_at IS NOT NULL
                    ORDER BY c.next_review_at ASC
                    """
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT c.*, t.title AS topic_title, t.domain AS topic_domain
                    FROM concepts c
                    JOIN topics t ON t.id = c.topic_id
                    WHERE c.next_review_at IS NOT NULL AND c.next_review_at <= ?
                    ORDER BY c.next_review_at ASC
                    """,
                    (now_iso,),
                ).fetchall()
            items = []
            now = utc_now()
            for r in rows:
                due_dt = parse_iso(r["next_review_at"])
                overdue_days = (
                    round((now - due_dt).total_seconds() / 86400.0, 1) if due_dt else 0.0
                )
                scores = self.get_dimension_scores(r["topic_id"], r["id"])
                items.append(
                    {
                        "concept_id": r["id"],
                        "topic_id": r["topic_id"],
                        "topic_title": r["topic_title"],
                        "topic_domain": r["topic_domain"],
                        "chapter_num": r["chapter_num"],
                        "title": r["title"],
                        "stage": r["stage"],
                        "srs_step": r["srs_step"],
                        "srs_interval_days": r["srs_interval_days"],
                        "next_review_at": r["next_review_at"],
                        "last_reviewed_at": r["last_reviewed_at"],
                        "is_due": overdue_days >= 0,
                        "overdue_days": overdue_days,
                        "retention_score": scores["retention"]["score"],
                    }
                )
            return items

    # ---------------- misconceptions & unresolved questions ----------------
    def list_misconceptions(self, topic_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM misconceptions WHERE topic_id=? ORDER BY status ASC, created_at DESC",
                (topic_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def add_misconception(
        self,
        topic_id: str,
        description: str,
        concept_id: str | None = None,
        evidence_quote: str = "",
    ) -> dict[str, Any]:
        with self._lock:
            mid = _new_id("mis")
            now = iso_utc(utc_now())
            self._conn.execute(
                """
                INSERT INTO misconceptions(
                    id, topic_id, concept_id, description, evidence_quote, status, resolution_note, created_at
                ) VALUES (?, ?, ?, ?, ?, 'active', '', ?)
                """,
                (mid, topic_id, concept_id, description, evidence_quote, now),
            )
            self._conn.commit()
            return dict(
                self._conn.execute("SELECT * FROM misconceptions WHERE id=?", (mid,)).fetchone()
            )

    def update_misconception(
        self, misconception_id: str, status: str, resolution_note: str = ""
    ) -> dict[str, Any] | None:
        with self._lock:
            resolved_at = iso_utc(utc_now()) if status == "resolved" else None
            self._conn.execute(
                "UPDATE misconceptions SET status=?, resolution_note=?, resolved_at=? WHERE id=?",
                (status, resolution_note, resolved_at, misconception_id),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM misconceptions WHERE id=?", (misconception_id,)
            ).fetchone()
            return dict(row) if row else None

    def list_unresolved_questions(self, topic_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM unresolved_questions WHERE topic_id=? ORDER BY status DESC, created_at DESC",
                (topic_id,),
            ).fetchall()
            return [dict(r) for r in rows]

    def add_unresolved_question(
        self, topic_id: str, question: str, concept_id: str | None = None
    ) -> dict[str, Any]:
        with self._lock:
            qid = _new_id("uq")
            now = iso_utc(utc_now())
            self._conn.execute(
                """
                INSERT INTO unresolved_questions(
                    id, topic_id, concept_id, question, status, answer_note, created_at
                ) VALUES (?, ?, ?, ?, 'open', '', ?)
                """,
                (qid, topic_id, concept_id, question, now),
            )
            self._conn.commit()
            return dict(
                self._conn.execute(
                    "SELECT * FROM unresolved_questions WHERE id=?", (qid,)
                ).fetchone()
            )

    def update_unresolved_question(
        self, qid: str, status: str, answer_note: str = ""
    ) -> dict[str, Any] | None:
        with self._lock:
            self._conn.execute(
                "UPDATE unresolved_questions SET status=?, answer_note=? WHERE id=?",
                (status, answer_note, qid),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM unresolved_questions WHERE id=?", (qid,)
            ).fetchone()
            return dict(row) if row else None

    # ---------------- messages ----------------
    def add_message(
        self,
        *,
        topic_id: str,
        role: str,
        content: str,
        concept_id: str | None = None,
        command: str = "free",
        strategy_tags: list[str] | None = None,
        thoughts: str = "",
        closed_book: bool = False,
    ) -> dict[str, Any]:
        with self._lock:
            mid = _new_id("msg")
            now = iso_utc(utc_now())
            self._conn.execute(
                """
                INSERT INTO messages(
                    id, topic_id, concept_id, role, command, strategy_tags_json,
                    content, thoughts, closed_book, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    topic_id,
                    concept_id,
                    role,
                    command,
                    _jdump(strategy_tags or []),
                    content,
                    thoughts,
                    1 if closed_book else 0,
                    now,
                ),
            )
            self._conn.commit()
            return self.get_message(mid)  # type: ignore[return-value]

    def get_message(self, message_id: str) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute("SELECT * FROM messages WHERE id=?", (message_id,)).fetchone()
            if not r:
                return None
            return self._row_to_message(r)

    def get_latest_explain_message(
        self, topic_id: str, concept_id: str
    ) -> dict[str, Any] | None:
        with self._lock:
            r = self._conn.execute(
                "SELECT * FROM messages WHERE topic_id=? AND concept_id=? "
                "AND role='mentor' AND command='explain' ORDER BY created_at DESC LIMIT 1",
                (topic_id, concept_id),
            ).fetchone()
            return self._row_to_message(r) if r else None

    def list_messages(
        self, topic_id: str, concept_id: str | None = None, limit: int = 80
    ) -> list[dict[str, Any]]:
        with self._lock:
            if concept_id:
                rows = self._conn.execute(
                    "SELECT * FROM messages WHERE topic_id=? AND concept_id=? "
                    "ORDER BY created_at DESC LIMIT ?",
                    (topic_id, concept_id, limit),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM messages WHERE topic_id=? AND concept_id IS NULL "
                    "ORDER BY created_at DESC LIMIT ?",
                    (topic_id, limit),
                ).fetchall()
            return [self._row_to_message(r) for r in reversed(rows)]

    def delete_message(self, message_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM messages WHERE id=?", (message_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def clear_messages(self, topic_id: str, concept_id: str | None = None) -> int:
        with self._lock:
            if concept_id:
                cur = self._conn.execute(
                    "DELETE FROM messages WHERE topic_id=? AND concept_id=?",
                    (topic_id, concept_id),
                )
            else:
                cur = self._conn.execute("DELETE FROM messages WHERE topic_id=?", (topic_id,))
            self._conn.commit()
            return cur.rowcount

    def _row_to_message(self, r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "topic_id": r["topic_id"],
            "concept_id": r["concept_id"],
            "role": r["role"],
            "command": r["command"],
            "strategy_tags": _jload(r["strategy_tags_json"], []),
            "content": r["content"],
            "thoughts": r["thoughts"],
            "closed_book": bool(r["closed_book"]),
            "created_at": r["created_at"],
        }

    # ---------------- widgets ----------------
    def list_widgets(self, topic_id: str, concept_id: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if concept_id:
                rows = self._conn.execute(
                    "SELECT * FROM saved_widgets WHERE topic_id=? AND (concept_id=? OR concept_id IS NULL) "
                    "ORDER BY pinned DESC, created_at DESC",
                    (topic_id, concept_id),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM saved_widgets WHERE topic_id=? ORDER BY pinned DESC, created_at DESC",
                    (topic_id,),
                ).fetchall()
            return [self._row_to_widget(r) for r in rows]

    def save_widget(
        self,
        *,
        topic_id: str,
        title: str,
        html_content: str,
        concept_id: str | None = None,
        description: str = "",
        source: str = "ai_generated",
        pinned: bool = True,
        slug: str = "",
    ) -> dict[str, Any]:
        with self._lock:
            wid = _new_id("wid")
            now = iso_utc(utc_now())
            self._conn.execute(
                """
                INSERT INTO saved_widgets(
                    id, topic_id, concept_id, slug, title, description, html_content,
                    source, pinned, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    wid,
                    topic_id,
                    concept_id,
                    slug or wid,
                    title,
                    description,
                    html_content,
                    source,
                    1 if pinned else 0,
                    now,
                ),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM saved_widgets WHERE id=?", (wid,)).fetchone()
            return self._row_to_widget(row)

    def toggle_widget_pin(self, widget_id: str, pinned: bool) -> dict[str, Any] | None:
        with self._lock:
            self._conn.execute(
                "UPDATE saved_widgets SET pinned=? WHERE id=?",
                (1 if pinned else 0, widget_id),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM saved_widgets WHERE id=?", (widget_id,)).fetchone()
            return self._row_to_widget(row) if row else None

    def delete_widget(self, widget_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM saved_widgets WHERE id=?", (widget_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def _row_to_widget(self, r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "topic_id": r["topic_id"],
            "concept_id": r["concept_id"],
            "slug": r["slug"],
            "title": r["title"],
            "description": r["description"],
            "html_content": r["html_content"],
            "source": r["source"],
            "pinned": bool(r["pinned"]),
            "created_at": r["created_at"],
        }

    # ---------------- NotebookLM-style per-unit sources ----------------
    def _row_to_source(self, r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "topic_id": r["topic_id"],
            "concept_id": r["concept_id"],
            "seq": int(r["seq"]),
            "label": f"S{int(r['seq'])}",
            "kind": r["kind"],
            "origin": r["origin"],
            "title": r["title"],
            "url": r["url"],
            "domain": r["domain"],
            "tier": int(r["tier"]),
            "status": r["status"],
            "enabled": bool(r["enabled"]),
            "relevance": int(r["relevance"]),
            "note": r["note"],
            "error": r["error"],
            "char_count": int(r["char_count"]),
            "meta": _jload(r["meta_json"], {}),
            "created_at": r["created_at"],
            "updated_at": r["updated_at"],
        }

    def add_unit_source(
        self,
        *,
        concept_id: str,
        kind: str,
        origin: str,
        title: str,
        url: str = "",
        domain: str = "",
        tier: int = 3,
        status: str = "ready",
        enabled: bool = True,
        relevance: int = 2,
        note: str = "",
        error: str = "",
        meta: dict[str, Any] | None = None,
        chunks: list[dict[str, str]] | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            concept = self.get_concept(concept_id)
            if not concept:
                raise KeyError(f"Concept not found: {concept_id}")
            row = self._conn.execute(
                "SELECT COALESCE(MAX(seq), 0) AS m FROM unit_sources WHERE concept_id=?",
                (concept_id,),
            ).fetchone()
            seq = int(row["m"] or 0) + 1
            sid = _new_id("src_")
            now = iso_utc(utc_now())
            chunk_list = list(chunks or [])
            char_count = sum(len(c.get("text", "")) for c in chunk_list)
            self._conn.execute(
                """INSERT INTO unit_sources(id, topic_id, concept_id, seq, kind, origin, title, url, domain,
                   tier, status, enabled, relevance, note, error, char_count, meta_json, created_at, updated_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    sid, concept["topic_id"], concept_id, seq, kind, origin, title[:300], url[:2000],
                    domain[:200], int(tier), status, 1 if enabled else 0, int(relevance), note[:600],
                    error[:600], char_count, _jdump(meta or {}), now, now,
                ),
            )
            for i, ch in enumerate(chunk_list):
                self._conn.execute(
                    "INSERT INTO source_chunks(id, source_id, concept_id, idx, heading, text, selected) VALUES (?,?,?,?,?,?,?)",
                    (
                        _new_id("chk_"), sid, concept_id, i, str(ch.get("heading", ""))[:200],
                        str(ch.get("text", "")), 1 if ch.get("selected") else 0,
                    ),
                )
            self._conn.commit()
            got = self.get_unit_source(sid)
            assert got is not None
            return got

    def get_unit_source(self, source_id: str) -> dict[str, Any] | None:
        r = self._conn.execute("SELECT * FROM unit_sources WHERE id=?", (source_id,)).fetchone()
        return self._row_to_source(r) if r else None

    def list_unit_sources(self, concept_id: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM unit_sources WHERE concept_id=? ORDER BY seq", (concept_id,)
        ).fetchall()
        out = [self._row_to_source(r) for r in rows]
        if out:
            counts = {
                str(r["source_id"]): (int(r["n"]), int(r["sel"] or 0))
                for r in self._conn.execute(
                    "SELECT source_id, COUNT(*) AS n, SUM(selected) AS sel FROM source_chunks WHERE concept_id=? GROUP BY source_id",
                    (concept_id,),
                ).fetchall()
            }
            for s in out:
                n, sel = counts.get(s["id"], (0, 0))
                s["chunk_count"] = n
                s["selected_count"] = sel
        return out

    def find_topic_source_by_url(self, topic_id: str, url: str) -> dict[str, Any] | None:
        r = self._conn.execute(
            "SELECT * FROM unit_sources WHERE topic_id=? AND url=? AND status='ready' ORDER BY created_at LIMIT 1",
            (topic_id, url),
        ).fetchone()
        return self._row_to_source(r) if r else None

    def update_unit_source(self, source_id: str, fields: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {"enabled", "title", "note", "relevance", "tier", "status", "error"}
        sets: list[str] = []
        vals: list[Any] = []
        for k, v in fields.items():
            if k not in allowed or v is None:
                continue
            if k == "enabled":
                v = 1 if v else 0
            sets.append(f"{k}=?")
            vals.append(v)
        if not sets:
            return self.get_unit_source(source_id)
        sets.append("updated_at=?")
        vals.append(iso_utc(utc_now()))
        vals.append(source_id)
        with self._lock:
            self._conn.execute(f"UPDATE unit_sources SET {', '.join(sets)} WHERE id=?", vals)
            self._conn.commit()
        return self.get_unit_source(source_id)

    def delete_unit_source(self, source_id: str) -> bool:
        with self._lock:
            self._conn.execute("DELETE FROM source_chunks WHERE source_id=?", (source_id,))
            cur = self._conn.execute("DELETE FROM unit_sources WHERE id=?", (source_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def list_source_chunks(self, source_id: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT id, idx, heading, text, selected FROM source_chunks WHERE source_id=? ORDER BY idx",
            (source_id,),
        ).fetchall()
        return [
            {"id": r["id"], "idx": int(r["idx"]), "heading": r["heading"], "text": r["text"], "selected": bool(r["selected"])}
            for r in rows
        ]

    def set_selected_chunks(self, concept_id: str, chunk_ids: list[str]) -> None:
        with self._lock:
            self._conn.execute("UPDATE source_chunks SET selected=0 WHERE concept_id=?", (concept_id,))
            for cid in chunk_ids:
                self._conn.execute(
                    "UPDATE source_chunks SET selected=1 WHERE id=? AND concept_id=?", (cid, concept_id)
                )
            self._conn.commit()

    def list_unit_chunks(self, concept_id: str) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            """SELECT c.id, c.source_id, c.idx, c.heading, c.text, c.selected, s.seq, s.tier
               FROM source_chunks c JOIN unit_sources s ON s.id=c.source_id
               WHERE c.concept_id=? AND s.status='ready' ORDER BY s.seq, c.idx""",
            (concept_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def build_unit_source_context(self, concept_id: str, *, max_chars: int = 20000) -> tuple[str, list[dict[str, Any]]]:
        """Return (prompt_block, used_sources) with verbatim excerpts of enabled unit sources."""
        sources = [
            s for s in self.list_unit_sources(concept_id) if s["enabled"] and s["status"] == "ready"
        ]
        if not sources:
            return "", []
        # most relevant first (as rated by the research agent), then authority tier, then seq
        sources.sort(key=lambda s: (-s["relevance"], s["tier"], s["seq"]))
        per_source_budget = max(900, max_chars // max(1, min(len(sources), 12)))
        blocks: list[str] = []
        used: list[dict[str, Any]] = []
        total = 0
        for s in sources:
            chunks = self.list_source_chunks(s["id"])
            picked = [c for c in chunks if c["selected"]] or chunks[:2]
            if not picked:
                continue
            head = f"### [{s['label']}] {s['title'] or s['domain'] or '使用者筆記'}"
            if s["domain"]:
                head += f" — {s['domain']}"
            head += f"（可信度：{s['tier']}級）"
            lines = [head]
            spent = 0
            for c in picked:
                txt = c["text"].strip()
                room = min(per_source_budget - spent, max_chars - total - spent)
                if room < 200:
                    break
                if len(txt) > room:
                    txt = txt[:room].rstrip() + "…"
                sec = f"§{c['heading']}" if c["heading"] else f"段{c['idx'] + 1}"
                lines.append(f"[{s['label']}·{sec[:60]}]\n{txt}")
                spent += len(txt)
            if len(lines) > 1:
                blocks.append("\n".join(lines))
                used.append(s)
                total += spent
            if total >= max_chars - 200:
                break
        return "\n\n".join(blocks), used

    def upsert_research_job(self, concept_id: str, **fields: Any) -> dict[str, Any]:
        with self._lock:
            concept = self.get_concept(concept_id)
            if not concept:
                raise KeyError(concept_id)
            now = iso_utc(utc_now())
            existing = self._conn.execute(
                "SELECT concept_id FROM research_jobs WHERE concept_id=?", (concept_id,)
            ).fetchone()
            if not existing:
                self._conn.execute(
                    "INSERT INTO research_jobs(concept_id, topic_id, status, updated_at) VALUES (?,?,?,?)",
                    (concept_id, concept["topic_id"], "queued", now),
                )
            allowed = {
                "status", "message", "candidates_count", "sources_added", "started_at", "finished_at",
            }
            sets = ["updated_at=?"]
            vals: list[Any] = [now]
            for k, v in fields.items():
                if k == "queries":
                    sets.append("queries_json=?")
                    vals.append(_jdump(list(v or [])))
                elif k in allowed:
                    sets.append(f"{k}=?")
                    vals.append(v)
            vals.append(concept_id)
            self._conn.execute(f"UPDATE research_jobs SET {', '.join(sets)} WHERE concept_id=?", vals)
            self._conn.commit()
            got = self.get_research_job(concept_id)
            assert got is not None
            return got

    def get_research_job(self, concept_id: str) -> dict[str, Any] | None:
        r = self._conn.execute("SELECT * FROM research_jobs WHERE concept_id=?", (concept_id,)).fetchone()
        if not r:
            return None
        return {
            "concept_id": r["concept_id"],
            "topic_id": r["topic_id"],
            "status": r["status"],
            "message": r["message"],
            "queries": _jload(r["queries_json"], []),
            "candidates_count": int(r["candidates_count"]),
            "sources_added": int(r["sources_added"]),
            "started_at": r["started_at"],
            "finished_at": r["finished_at"],
            "updated_at": r["updated_at"],
        }

    def list_pending_research_jobs(self) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT concept_id FROM research_jobs WHERE status NOT IN ('done','failed') ORDER BY updated_at"
        ).fetchall()
        return [j for j in (self.get_research_job(str(r["concept_id"])) for r in rows) if j]

    def topic_source_overview(self, topic_id: str) -> dict[str, dict[str, Any]]:
        """Per-concept {source_count, enabled_count, research_status} for the topic."""
        out: dict[str, dict[str, Any]] = {}
        for r in self._conn.execute(
            """SELECT concept_id, SUM(CASE WHEN status='ready' THEN 1 ELSE 0 END) AS n, SUM(CASE WHEN enabled=1 AND status='ready' THEN 1 ELSE 0 END) AS en
               FROM unit_sources WHERE topic_id=? GROUP BY concept_id""",
            (topic_id,),
        ).fetchall():
            out[str(r["concept_id"])] = {"source_count": int(r["n"] or 0), "enabled_count": int(r["en"] or 0)}
        for r in self._conn.execute(
            "SELECT concept_id, status, message FROM research_jobs WHERE topic_id=?", (topic_id,)
        ).fetchall():
            d = out.setdefault(str(r["concept_id"]), {"source_count": 0, "enabled_count": 0})
            d["research_status"] = r["status"]
            d["research_message"] = r["message"]
        return out

    # ---------------- assessor atomic application & veto rollback ----------------
    def apply_assessor_output(
        self,
        *,
        topic_id: str,
        concept_id: str | None,
        message_id: str,
        user_message: str,
        command: str,
        assessor_model: str,
        assessment: AssessorOutput,
    ) -> dict[str, Any]:
        """Atomically apply validated Assessor findings with +/-1 clamping & quote grounding.

        Captures exact pre-update state in `previous_snapshot_json` so the learner
        can Veto/Rollback any automated change with 1 click.
        """
        with self._lock:
            now = iso_utc(utc_now())
            target_cid = concept_id or ""
            prev_scores = self.get_dimension_scores(topic_id, target_cid)
            prev_concept = self.get_concept(concept_id) if concept_id else None
            prev_topic = self.get_topic(topic_id)

            snapshot: dict[str, Any] = {
                "concept_id": target_cid,
                "dimension_scores": {},
                "stage": prev_concept["stage"] if prev_concept else None,
                "difficulty": (
                    prev_concept["difficulty"]
                    if prev_concept
                    else (prev_topic["difficulty"] if prev_topic else None)
                ),
                "added_misconception_ids": [],
                "resolved_misconception_ids": [],
                "added_question_ids": [],
                "prereq_prev": {},
            }
            changes: dict[str, Any] = {
                "dimension_updates": [],
                "rejected_updates": [],
                "stage_change": None,
                "difficulty_change": None,
                "new_misconceptions": [],
                "resolved_misconceptions": [],
                "new_unresolved_questions": [],
                "suggested_subunits": [],
                "prerequisite_updates": [],
                "review_recorded": None,
            }

            if assessment.should_update:
                # 1. Dimension score updates (max +/-1 per turn + quote grounded in user text)
                for upd in assessment.dimension_updates:
                    if upd.dimension not in ASSESSABLE_DIMENSIONS:
                        continue
                    old_entry = prev_scores[upd.dimension]
                    old_score = int(old_entry["score"])
                    final_score, was_clamped, valid = clamp_dimension_delta(
                        old_score, upd.score, upd.evidence_quote, user_message
                    )
                    if not valid:
                        changes["rejected_updates"].append(
                            {
                                "dimension": upd.dimension,
                                "proposed": upd.score,
                                "reason": "引用證據未出現在學習者原話中，已攔截",
                                "evidence_quote": upd.evidence_quote,
                            }
                        )
                        continue
                    if final_score != old_score or not old_entry["evidence_quote"]:
                        snapshot["dimension_scores"][upd.dimension] = dict(old_entry)
                        self._conn.execute(
                            """
                            INSERT INTO dimension_scores(
                                topic_id, concept_id, dimension, score, evidence_quote, reasoning, source, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, 'assessor', ?)
                            ON CONFLICT(topic_id, concept_id, dimension) DO UPDATE SET
                                score=excluded.score,
                                evidence_quote=excluded.evidence_quote,
                                reasoning=excluded.reasoning,
                                source='assessor',
                                updated_at=excluded.updated_at
                            """,
                            (
                                topic_id,
                                target_cid,
                                upd.dimension,
                                final_score,
                                upd.evidence_quote,
                                upd.reasoning,
                                now,
                            ),
                        )
                        changes["dimension_updates"].append(
                            {
                                "dimension": upd.dimension,
                                "old_score": old_score,
                                "new_score": final_score,
                                "proposed_score": upd.score,
                                "clamped": was_clamped,
                                "evidence_quote": upd.evidence_quote,
                                "reasoning": upd.reasoning,
                            }
                        )

                # 2. Misconceptions (add & resolve — evaluated before stage floor so newly resolved gaps count immediately)
                existing_active = {
                    m["description"].strip().lower()
                    for m in self.list_misconceptions(topic_id)
                    if m["status"] == "active"
                }
                for mf in assessment.new_misconceptions[:3]:
                    if mf.description.strip().lower() in existing_active:
                        continue
                    mid = _new_id("mis")
                    self._conn.execute(
                        """
                        INSERT INTO misconceptions(
                            id, topic_id, concept_id, description, evidence_quote, status, resolution_note, created_at
                        ) VALUES (?, ?, ?, ?, ?, 'active', '', ?)
                        """,
                        (mid, topic_id, concept_id, mf.description, mf.evidence_quote, now),
                    )
                    snapshot["added_misconception_ids"].append(mid)
                    changes["new_misconceptions"].append(
                        {"id": mid, "description": mf.description, "evidence_quote": mf.evidence_quote}
                    )

                for rid in assessment.resolved_misconception_ids:
                    row = self._conn.execute(
                        "SELECT id, status FROM misconceptions WHERE id=? AND topic_id=?",
                        (rid, topic_id),
                    ).fetchone()
                    if row and row["status"] == "active":
                        self._conn.execute(
                            "UPDATE misconceptions SET status='resolved', resolution_note=?, resolved_at=? WHERE id=?",
                            ("經後續口述與問答驗證已釐清", now, rid),
                        )
                        snapshot["resolved_misconception_ids"].append(rid)
                        changes["resolved_misconceptions"].append(rid)

                # 3. Cognitive stage progression (max +1 step per turn + deterministic grounded stage floor)
                if prev_concept:
                    old_st = prev_concept["stage"]
                    old_ord = STAGE_ORDER.get(old_st, 0)
                    eff_rec_stage = assessment.recommended_stage

                    if not eff_rec_stage and not changes["new_misconceptions"]:
                        cur_dim_scores = self.get_dimension_scores(topic_id, target_cid)
                        active_unit_mis_row = self._conn.execute(
                            "SELECT COUNT(*) AS cnt FROM misconceptions "
                            "WHERE topic_id=? AND concept_id=? AND status='active'",
                            (topic_id, concept_id),
                        ).fetchone()
                        active_unit_mis = (
                            int(active_unit_mis_row["cnt"] or 0) if active_unit_mis_row else 0
                        )
                        if active_unit_mis == 0:
                            c_score = int(cur_dim_scores["conceptual"]["score"])
                            m_score = int(cur_dim_scores["mechanism"]["score"])
                            a_score = int(cur_dim_scores["analytical"]["score"])
                            p_score = int(cur_dim_scores["practical"]["score"])
                            ps_score = int(cur_dim_scores["problem_solving"]["score"])
                            recall_ok = (
                                assessment.review_recall_score is not None
                                and int(assessment.review_recall_score) >= 3
                            )
                            if (
                                command in ("quiz", "challenge")
                                and old_ord >= STAGE_ORDER["explained"]
                                and old_ord < STAGE_ORDER["applied"]
                                and (max(a_score, p_score, ps_score) >= 3 or recall_ok)
                            ):
                                eff_rec_stage = "applied"
                            elif (
                                old_ord < STAGE_ORDER["explained"]
                                and c_score >= 3
                                and m_score >= 3
                            ):
                                eff_rec_stage = "explained"

                    if eff_rec_stage:
                        rec_ord = STAGE_ORDER.get(eff_rec_stage, old_ord)
                        # Only advance at most 1 stage per turn unless demoting
                        if rec_ord > old_ord + 1:
                            inv = {v: k for k, v in STAGE_ORDER.items()}
                            new_st = inv[old_ord + 1]
                        else:
                            new_st = eff_rec_stage
                        if new_st != old_st:
                            self._conn.execute(
                                "UPDATE concepts SET stage=?, updated_at=? WHERE id=?",
                                (new_st, now, concept_id),
                            )
                            changes["stage_change"] = {"from": old_st, "to": new_st}
                            # Schedule initial Day 1 review if newly understood/explained
                            if (
                                new_st in ("understood", "explained", "applied", "mastered")
                                and not prev_concept.get("next_review_at")
                            ):
                                _, iv, next_at = compute_next_review(0, 1, 2)
                                self._conn.execute(
                                    "UPDATE concepts SET srs_step=0, srs_interval_days=?, next_review_at=? WHERE id=?",
                                    (iv, next_at, concept_id),
                                )

                # 4. Difficulty adaptation
                if assessment.recommended_difficulty:
                    if prev_concept and prev_concept["difficulty"] != assessment.recommended_difficulty:
                        self._conn.execute(
                            "UPDATE concepts SET difficulty=?, updated_at=? WHERE id=?",
                            (assessment.recommended_difficulty, now, concept_id),
                        )
                        changes["difficulty_change"] = {
                            "from": prev_concept["difficulty"],
                            "to": assessment.recommended_difficulty,
                        }
                    elif prev_topic and not prev_concept and prev_topic["difficulty"] != assessment.recommended_difficulty:
                        self._conn.execute(
                            "UPDATE topics SET difficulty=?, updated_at=? WHERE id=?",
                            (assessment.recommended_difficulty, now, topic_id),
                        )
                        changes["difficulty_change"] = {
                            "from": prev_topic["difficulty"],
                            "to": assessment.recommended_difficulty,
                        }

                # 5. Unresolved questions
                for q in assessment.new_unresolved_questions[:3]:
                    qid = _new_id("uq")
                    self._conn.execute(
                        """
                        INSERT INTO unresolved_questions(
                            id, topic_id, concept_id, question, status, answer_note, created_at
                        ) VALUES (?, ?, ?, ?, 'open', '', ?)
                        """,
                        (qid, topic_id, concept_id, q, now),
                    )
                    snapshot["added_question_ids"].append(qid)
                    changes["new_unresolved_questions"].append({"id": qid, "question": q})

                # 6. Prerequisite updates
                for pu in assessment.prerequisite_updates:
                    pid = str(pu.get("id") or "")
                    st = str(pu.get("status") or "")
                    note = str(pu.get("note") or "")[:300]
                    if pid and st in ("unknown", "known", "gap", "remediated"):
                        prow = self._conn.execute(
                            "SELECT status, diagnostic_note FROM prerequisites WHERE id=? AND topic_id=?",
                            (pid, topic_id),
                        ).fetchone()
                        if prow and prow["status"] != st:
                            snapshot["prereq_prev"][pid] = {
                                "status": prow["status"],
                                "diagnostic_note": prow["diagnostic_note"],
                            }
                            self._conn.execute(
                                "UPDATE prerequisites SET status=?, diagnostic_note=? WHERE id=?",
                                (st, note or prow["diagnostic_note"], pid),
                            )
                            changes["prerequisite_updates"].append(
                                {"id": pid, "from": prow["status"], "to": st}
                            )

                # 7. Deterministic SRS review trigger when in review/quiz mode
                if (
                    concept_id
                    and command in ("review", "quiz", "capstone_viva")
                    and assessment.review_recall_score is not None
                ):
                    rev = self.record_concept_review(
                        concept_id,
                        int(assessment.review_recall_score),
                        note=assessment.summary[:200],
                    )
                    changes["review_recorded"] = rev

            # Suggested dynamic sub-units (always evaluated even when should_update=False,
            # e.g., when learner explicitly says they don't understand an underlying concept;
            # never auto-inserted into the tree until learner clicks confirm!)
            if concept_id and assessment.suggested_subunits:
                existing_titles = {
                    c["title"].strip().lower() for c in self.list_concepts(topic_id)
                }
                for sub in assessment.suggested_subunits[:2]:
                    if sub.title.strip().lower() in existing_titles:
                        continue
                    if is_evidence_grounded(sub.evidence_quote, user_message):
                        changes["suggested_subunits"].append(
                            {
                                "title": sub.title.strip(),
                                "summary": sub.summary.strip(),
                                "reason": sub.reason.strip(),
                                "evidence_quote": sub.evidence_quote.strip(),
                            }
                        )

            has_any_change = any(
                [
                    changes["dimension_updates"],
                    changes["stage_change"],
                    changes["difficulty_change"],
                    changes["new_misconceptions"],
                    changes["resolved_misconceptions"],
                    changes["new_unresolved_questions"],
                    changes["suggested_subunits"],
                    changes["prerequisite_updates"],
                    changes["review_recorded"],
                ]
            )
            audit_id = _new_id("aud")
            status = "applied" if has_any_change else "skipped"
            self._conn.execute(
                """
                INSERT INTO assessment_audits(
                    id, topic_id, concept_id, message_id, assessor_model, summary,
                    raw_json, applied_changes_json, previous_snapshot_json, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    audit_id,
                    topic_id,
                    concept_id,
                    message_id,
                    assessor_model,
                    assessment.summary,
                    assessment.model_dump_json(),
                    _jdump(changes),
                    _jdump(snapshot),
                    status,
                    now,
                ),
            )
            self._conn.commit()
            return self.get_audit(audit_id)  # type: ignore[return-value]

    def record_failed_audit(
        self,
        *,
        topic_id: str,
        concept_id: str | None,
        message_id: str,
        assessor_model: str,
        error_msg: str,
    ) -> dict[str, Any]:
        with self._lock:
            audit_id = _new_id("aud")
            now = iso_utc(utc_now())
            self._conn.execute(
                """
                INSERT INTO assessment_audits(
                    id, topic_id, concept_id, message_id, assessor_model, summary,
                    raw_json, applied_changes_json, previous_snapshot_json, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, '{}', '{}', '{}', 'failed', ?)
                """,
                (audit_id, topic_id, concept_id, message_id, assessor_model, error_msg[:400], now),
            )
            self._conn.commit()
            return self.get_audit(audit_id)  # type: ignore[return-value]

    def veto_audit(self, audit_id: str) -> dict[str, Any] | None:
        """Roll back an Assessor audit atomically in SQLite (learner override)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM assessment_audits WHERE id=?", (audit_id,)
            ).fetchone()
            if not row:
                return None
            if row["status"] != "applied":
                return self._row_to_audit(row)

            snap = _jload(row["previous_snapshot_json"], {})
            topic_id = row["topic_id"]
            cid = snap.get("concept_id") or ""
            now = iso_utc(utc_now())

            for dim, prev in (snap.get("dimension_scores") or {}).items():
                self._conn.execute(
                    """
                    UPDATE dimension_scores
                    SET score=?, evidence_quote=?, reasoning=?, source=?, updated_at=?
                    WHERE topic_id=? AND concept_id=? AND dimension=?
                    """,
                    (
                        int(prev.get("score", 0)),
                        prev.get("evidence_quote", ""),
                        prev.get("reasoning", ""),
                        prev.get("source", "initial"),
                        prev.get("updated_at") or now,
                        topic_id,
                        cid,
                        dim,
                    ),
                )
            if cid and snap.get("stage"):
                self._conn.execute(
                    "UPDATE concepts SET stage=?, updated_at=? WHERE id=?",
                    (snap["stage"], now, cid),
                )
            if cid and snap.get("difficulty"):
                self._conn.execute(
                    "UPDATE concepts SET difficulty=?, updated_at=? WHERE id=?",
                    (snap["difficulty"], now, cid),
                )
            for mid in snap.get("added_misconception_ids") or []:
                self._conn.execute("DELETE FROM misconceptions WHERE id=?", (mid,))
            for rid in snap.get("resolved_misconception_ids") or []:
                self._conn.execute(
                    "UPDATE misconceptions SET status='active', resolution_note='', resolved_at=NULL WHERE id=?",
                    (rid,),
                )
            for qid in snap.get("added_question_ids") or []:
                self._conn.execute("DELETE FROM unresolved_questions WHERE id=?", (qid,))
            for pid, pprev in (snap.get("prereq_prev") or {}).items():
                self._conn.execute(
                    "UPDATE prerequisites SET status=?, diagnostic_note=? WHERE id=?",
                    (pprev.get("status", "unknown"), pprev.get("diagnostic_note", ""), pid),
                )
            self._conn.execute(
                "UPDATE assessment_audits SET status='vetoed' WHERE id=?", (audit_id,)
            )
            self._conn.commit()
            return self.get_audit(audit_id)

    def get_audit(self, audit_id: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM assessment_audits WHERE id=?", (audit_id,)
            ).fetchone()
            return self._row_to_audit(row) if row else None

    def list_audits(self, topic_id: str, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM assessment_audits WHERE topic_id=? ORDER BY created_at DESC LIMIT ?",
                (topic_id, limit),
            ).fetchall()
            return [self._row_to_audit(r) for r in rows]

    def _row_to_audit(self, r: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": r["id"],
            "topic_id": r["topic_id"],
            "concept_id": r["concept_id"],
            "message_id": r["message_id"],
            "assessor_model": r["assessor_model"],
            "summary": r["summary"],
            "applied_changes": _jload(r["applied_changes_json"], {}),
            "status": r["status"],
            "created_at": r["created_at"],
        }

    # ---------------- Markdown Export ----------------
    def export_topic_markdown(self, topic_id: str) -> str:
        detail = self.get_topic_detail(topic_id)
        if not detail:
            raise KeyError(f"Topic not found: {topic_id}")
        lines: list[str] = [
            f"# {detail['title']} — 個人學習紀錄與費曼手冊",
            "",
            f"- **領域 (Domain)**：{detail['domain']}",
            f"- **主題特性**：{', '.join(detail['characteristics'])}",
            f"- **當前難度**：{detail['difficulty']}",
            f"- **來源狀態**：{detail['source_status']}",
            f"- **匯出時間**：{iso_utc(utc_now())}",
            "",
            "## 1. 六維度能力評估（0–4 分，依主題動態配權）",
            "",
            "| 維度 | 分數 (0–4) | 主題權重 | 來源 |",
            "|---|---:|---:|---|",
        ]
        weights = detail["dimension_weights"]
        for dim in ALL_DIMENSIONS:
            d = detail["dimension_scores"][dim]
            w_pct = f"{weights.get(dim, 0) * 100:.0f}%"
            lines.append(
                f"| {d['label_zh']} ({d['label_en']}) | {d['score']} / 4 | {w_pct} | {d['source']} |"
            )

        if detail["prerequisites"]:
            lines.extend(["", "## 2. 前置知識依賴圖（Prerequisites）", ""])
            for p in detail["prerequisites"]:
                note = f" — {p['diagnostic_note']}" if p["diagnostic_note"] else ""
                lines.append(f"- **[{p['status']}] {p['title']}**：{p['description']}{note}")

        lines.extend(["", "## 3. 學習單元樹、個人費曼筆記與複習排程", ""])
        for c in detail["concepts"]:
            due_str = c["next_review_at"][:10] if c["next_review_at"] else "尚未排程"
            depth = int(c.get("depth") or 0)
            heading_hashes = "#" * min(6, 3 + depth)
            lvl_tag = f"[L{depth}] " if depth > 0 else ""
            lines.append(
                f"{heading_hashes} {lvl_tag}{c['title']} (`{c['stage']}` | SRS: {c['srs_interval_days']}d | 下次複習: {due_str})"
            )
            if c["summary"]:
                lines.append(f"> {c['summary']}")
            if c.get("feynman_notes"):
                lines.extend(["", "**我的費曼白話筆記：**"])
                for idx, fn in enumerate(c["feynman_notes"], start=1):
                    lines.append(f"{idx}. **{fn['title']}**")
                    if fn.get("content"):
                        for ln in str(fn["content"]).splitlines():
                            lines.append(f"   {ln}" if ln.strip() else "")
            elif c["feynman_note"]:
                lines.extend(["", "**我的費曼白話筆記：**", c["feynman_note"]])
            if c["core_mechanisms"]:
                lines.append("")
                lines.append("**核心骨幹模組：** " + "；".join(c["core_mechanisms"]))
            if c.get("scope_exclusions"):
                lines.append("**刻意不教邊界：** " + "；".join(c["scope_exclusions"]))
            if c.get("context_links"):
                lines.append("**上下文關聯：** " + "；".join(c["context_links"]))
            lines.append("")

        lines.extend(["## 4. 誤區帳本（Misconceptions）", ""])
        if detail["misconceptions"]:
            for m in detail["misconceptions"]:
                badge = "✅ 已釐清" if m["status"] == "resolved" else "⚠️ 待釐清"
                lines.append(f"- {badge}：{m['description']}（引用：`{m['evidence_quote']}`）")
        else:
            lines.append("- 目前尚無記錄的誤區。")

        lines.extend(["", "## 5. 未解決問題（Unresolved Questions）", ""])
        if detail["unresolved_questions"]:
            for q in detail["unresolved_questions"]:
                badge = "✅" if q["status"] == "answered" else "❓"
                ans = f" → {q['answer_note']}" if q["answer_note"] else ""
                lines.append(f"- {badge} {q['question']}{ans}")
        else:
            lines.append("- 目前尚無待釐清問題。")

        if detail["reference_docs"]:
            lines.extend(["", "## 6. 推薦權威參考文件", ""])
            lines.append("| 對應章節 | 文件 | 閱讀重點 |")
            lines.append("|---|---|---|")
            for doc in detail["reference_docs"]:
                lines.append(
                    f"| {doc.get('chapters', '')} | {doc.get('title', '')} | {doc.get('focus', '')} |"
                )

        return "\n".join(lines).strip() + "\n"
