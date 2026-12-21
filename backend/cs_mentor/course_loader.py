"""Unified course loader: loads structured YAML course packs AND parses user Markdown outlines.

Both built-in verified course packs (such as `courses/coresight_stage1.yaml`) and
user-imported outlines go through the exact same SQLite persistence pipeline.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

import yaml

from .models import CS_DOMAINS, TOPIC_CHARACTERISTICS
from .storage import MentorStorage

logger = logging.getLogger("cs_mentor.course_loader")


def _slugify(text: str) -> str:
    ascii_part = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    if ascii_part:
        return ascii_part[:48]
    return f"topic-{abs(hash(text)) % 100000}"


def load_yaml_course_pack(
    storage: MentorStorage, yaml_path: Path, *, skip_if_exists: bool = True
) -> dict[str, Any] | None:
    """Load a verified YAML course pack (including pinned widget HTML files) into SQLite."""
    raw = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Invalid course YAML: {yaml_path}")

    slug = str(raw.get("slug") or _slugify(str(raw.get("title", "course"))))
    existing = storage.get_topic(slug)
    if existing and skip_if_exists:
        return existing

    domain = str(raw.get("domain") or "Computer Science Fundamentals")
    if domain not in CS_DOMAINS:
        domain = "Computer Science Fundamentals"
    chars = [c for c in (raw.get("characteristics") or []) if c in TOPIC_CHARACTERISTICS]
    if not chars:
        chars = ["Conceptual", "Mechanistic"]

    topic = storage.create_topic(
        slug=slug,
        title=str(raw["title"]),
        domain=domain,
        characteristics=chars,
        description=str(raw.get("description") or ""),
        difficulty=str(raw.get("difficulty") or "beginner"),
        source_status=str(raw.get("source_status") or "verified_pack"),
        reference_docs=list(raw.get("reference_docs") or []),
        capstone_questions=list(raw.get("capstone_questions") or []),
    )
    tid = topic["id"]

    # Prerequisites
    for idx, p in enumerate(raw.get("prerequisites") or []):
        if isinstance(p, str):
            storage.add_prerequisite(tid, title=p, order_idx=idx)
        elif isinstance(p, dict):
            storage.add_prerequisite(
                tid,
                title=str(p.get("title") or f"Prerequisite {idx + 1}"),
                description=str(p.get("description") or ""),
                status=str(p.get("status") or "unknown"),
                order_idx=idx,
            )

    # Learning Units (pure recursive tree: top-level Ch1..ChN are L0 units, concepts under them are L1 units)
    slug_to_cid: dict[str, str] = {}
    pending_deps: list[tuple[str, list[str]]] = []

    unit_counter = 0
    for ch_idx, ch in enumerate(raw.get("chapters") or []):
        ch_num = int(ch.get("chapter_num") or (ch_idx + 1))
        ch_title = str(ch.get("title") or f"Unit {ch_num}").strip()
        ch_ref = str(ch.get("reference_hint") or "")
        raw_children = list(ch.get("concepts") or [])

        unit_title = (
            ch_title
            if re.match(r"^(?:ch\s*\d+|第\s*\d+\s*章)", ch_title, re.IGNORECASE)
            else f"Ch{ch_num} · {ch_title}"
        )
        ch_slug = str(ch.get("slug") or f"ch{ch_num}-{_slugify(ch_title)}")
        child_titles = [str(c.get("title") or "").strip() for c in raw_children if c.get("title")]
        ch_summary = str(ch.get("summary") or "").strip() or (
            f"統整「{ch_title}」的全局心智模型與核心架構"
            + (f"，涵蓋子單元：{'、'.join(child_titles)}。" if child_titles else "。")
        )
        ch_mechanisms = list(ch.get("core_mechanisms") or []) or [
            f"{c['title']}：{str(c.get('summary') or '')[:120]}"
            if c.get("summary")
            else str(c["title"])
            for c in raw_children[:6]
            if c.get("title")
        ]
        ch_objectives = list(ch.get("learning_objectives") or []) or [
            f"能從全局視角說清「{ch_title}」的核心定位與各子單元之間的因果協作。"
        ]

        ch_exclusions = list(ch.get("scope_exclusions") or [])
        ch_context_links = list(ch.get("context_links") or [])
        ch_bp_status = str(ch.get("blueprint_status") or "").strip()
        if not ch_bp_status and ch_mechanisms and (ch_exclusions or ch_context_links):
            ch_bp_status = "auto"

        ch_unit = storage.add_concept(
            topic_id=tid,
            parent_concept_id=None,
            depth=0,
            slug=ch_slug,
            chapter_num=ch_num,
            chapter_title=ch_title,
            order_idx=ch_idx,
            title=unit_title,
            summary=ch_summary,
            analogy=str(ch.get("analogy") or ""),
            core_mechanisms=ch_mechanisms,
            scope_exclusions=ch_exclusions,
            context_links=ch_context_links,
            practical_applications=list(ch.get("practical_applications") or []),
            common_misconceptions=list(ch.get("common_misconceptions") or []),
            learning_objectives=ch_objectives,
            depends_on=[],
            reference_hint=ch_ref,
            blueprint_status=ch_bp_status,
            difficulty=str(ch.get("difficulty") or raw.get("difficulty") or "beginner"),
            source_status=str(raw.get("source_status") or "verified_pack"),
        )
        slug_to_cid[ch_slug] = ch_unit["id"]
        unit_counter += 1

        child_ids: list[str] = []
        for sub_idx, con in enumerate(raw_children):
            c_slug = str(con.get("slug") or _slugify(str(con.get("title", ""))))
            c_mechs = list(con.get("core_mechanisms") or [])
            c_exclusions = list(con.get("scope_exclusions") or [])
            c_context_links = list(con.get("context_links") or [])
            c_bp_status = str(con.get("blueprint_status") or "").strip()
            if not c_bp_status and c_mechs and (c_exclusions or c_context_links):
                c_bp_status = "auto"
            created = storage.add_concept(
                topic_id=tid,
                parent_concept_id=ch_unit["id"],
                depth=1,
                slug=c_slug,
                chapter_num=ch_num,
                chapter_title=ch_title,
                order_idx=sub_idx,
                title=str(con["title"]),
                summary=str(con.get("summary") or ""),
                analogy=str(con.get("analogy") or ""),
                core_mechanisms=c_mechs,
                scope_exclusions=c_exclusions,
                context_links=c_context_links,
                practical_applications=list(con.get("practical_applications") or []),
                common_misconceptions=list(con.get("common_misconceptions") or []),
                learning_objectives=list(con.get("learning_objectives") or []),
                depends_on=[],
                reference_hint=str(con.get("reference_hint") or ch_ref),
                blueprint_status=c_bp_status,
                difficulty=str(con.get("difficulty") or raw.get("difficulty") or "beginner"),
                source_status=str(raw.get("source_status") or "verified_pack"),
            )
            slug_to_cid[c_slug] = created["id"]
            child_ids.append(created["id"])
            raw_deps = list(con.get("depends_on") or [])
            if raw_deps:
                pending_deps.append((created["id"], raw_deps))
            unit_counter += 1

        if child_ids:
            storage.update_concept(ch_unit["id"], {"depends_on": child_ids})

    # Resolve concept dependencies by slug -> concept_id
    for cid, dep_slugs in pending_deps:
        resolved = [slug_to_cid[s] for s in dep_slugs if s in slug_to_cid]
        if resolved:
            storage.update_concept(cid, {"depends_on": resolved})

    # Load pre-verified interactive widgets attached to this pack
    base_dir = yaml_path.parent
    for w in raw.get("widgets") or []:
        file_rel = str(w.get("file") or "")
        if not file_rel:
            continue
        html_path = (base_dir / file_rel).resolve()
        if not html_path.is_file():
            logger.warning("Widget file missing: %s", html_path)
            continue
        html_content = html_path.read_text(encoding="utf-8")
        c_slug = str(w.get("concept_slug") or "")
        cid = slug_to_cid.get(c_slug) if c_slug else None
        storage.save_widget(
            topic_id=tid,
            concept_id=cid,
            slug=str(w.get("slug") or html_path.stem),
            title=str(w.get("title") or html_path.stem),
            description=str(w.get("description") or ""),
            html_content=html_content,
            source="verified_pack",
            pinned=True,
        )

    logger.info(
        "Loaded course pack '%s' (%d units, %d widgets)",
        topic["title"],
        unit_counter,
        len(raw.get("widgets") or []),
    )
    return storage.get_topic_detail(tid)


def ensure_builtin_courses(storage: MentorStorage, courses_dir: Path) -> list[str]:
    """Ensure all YAML packs in `courses/` are loaded once into SQLite."""
    loaded: list[str] = []
    if not courses_dir.is_dir():
        return loaded
    for yaml_path in sorted(courses_dir.glob("*.yaml")):
        try:
            res = load_yaml_course_pack(storage, yaml_path, skip_if_exists=True)
            if res:
                loaded.append(res["slug"])
        except Exception:
            logger.exception("Failed to load course pack: %s", yaml_path)
    return loaded


# ---------------------------------------------------------------------------
# Generic Markdown / Text Outline Importer (same SQLite pipeline!)
# ---------------------------------------------------------------------------

_CHAPTER_RE = re.compile(
    r"^(?:#{1,3}\s*)?(?:第\s*([0-9一二三四五六七八九十]+)\s*章|Chapter\s*([0-9]+)|Part\s*([0-9]+))[\s:：\-—]*(.+)$",
    re.IGNORECASE,
)
_HEADING_RE = re.compile(r"^(#{1,3})\s+(.+)$")
_BULLET_RE = re.compile(r"^\s*[\*\-•]\s+(.+)$")
_TABLE_ROW_RE = re.compile(r"^\s*\|(.+)\|\s*$")

_ZH_NUM = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9, "十": 10}


def _parse_int_num(tok: str, fallback: int) -> int:
    if tok.isdigit():
        return int(tok)
    return _ZH_NUM.get(tok, fallback)


def import_markdown_outline(
    storage: MentorStorage,
    *,
    title: str,
    domain: str,
    characteristics: list[str],
    outline_markdown: str,
    description: str = "",
    difficulty: str = "beginner",
    source_status: str = "user_outline",
) -> dict[str, Any]:
    """Parse any user-pasted Markdown/text study outline into a structured Topic + Concepts."""
    lines = outline_markdown.splitlines()
    chapters: list[dict[str, Any]] = []
    current_chapter: dict[str, Any] | None = None
    ref_docs: list[dict[str, str]] = []
    capstone_qs: list[dict[str, str]] = []

    in_capstone = False
    in_docs = False
    intro_lines: list[str] = []

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            continue

        # Detect special trailing sections (reference table / self-check)
        if any(k in line for k in ("推薦對照文件", "參考文件", "Reference Docs", "References")):
            in_docs = True
            in_capstone = False
            continue
        if any(k in line for k in ("自我檢測", "通關", "Self-Check", "Capstone", "總檢核")):
            in_capstone = True
            in_docs = False
            continue

        if in_docs:
            tm = _TABLE_ROW_RE.match(line)
            if tm:
                cols = [c.strip() for c in tm.group(1).split("|")]
                if len(cols) >= 2 and not all(set(c) <= set("-: ") for c in cols):
                    if cols[0] not in ("學習章節", "章節", "Chapter"):
                        ref_docs.append(
                            {
                                "chapters": cols[0],
                                "title": cols[1],
                                "focus": cols[2] if len(cols) >= 3 else "",
                            }
                        )
            continue

        if in_capstone:
            bm = _BULLET_RE.match(raw_line)
            if bm:
                q_text = bm.group(1).strip()
                if len(q_text) >= 6:
                    capstone_qs.append({"question": q_text, "rubric_focus": ""})
            continue

        cm = _CHAPTER_RE.match(line)
        if cm:
            num_tok = cm.group(1) or cm.group(2) or cm.group(3) or str(len(chapters) + 1)
            ch_num = _parse_int_num(num_tok, len(chapters) + 1)
            ch_title = cm.group(4).strip()
            current_chapter = {"chapter_num": ch_num, "title": ch_title, "concepts": []}
            chapters.append(current_chapter)
            continue

        hm = _HEADING_RE.match(line)
        if hm and len(hm.group(1)) <= 2:
            current_chapter = {
                "chapter_num": len(chapters) + 1,
                "title": hm.group(2).strip(),
                "concepts": [],
            }
            chapters.append(current_chapter)
            continue

        bm = _BULLET_RE.match(raw_line)
        if bm:
            item = bm.group(1).strip()
            parts = re.split(r"[：:]\s*", item, maxsplit=1)
            c_title = re.sub(r"^\*\*|\*\*$", "", parts[0]).strip()
            c_summary = parts[1].strip() if len(parts) > 1 else ""
            if c_title:
                if current_chapter is not None:
                    current_chapter["concepts"].append({"title": c_title, "summary": c_summary})
                else:
                    chapters.append(
                        {
                            "chapter_num": len(chapters) + 1,
                            "title": c_title,
                            "summary": c_summary,
                            "standalone_bullet": True,
                            "concepts": [],
                        }
                    )
            continue

        if current_chapter is None:
            intro_lines.append(line)
        elif not current_chapter["concepts"]:
            current_chapter["summary"] = (current_chapter.get("summary", "") + " " + line).strip()

    topic_desc = description.strip() or " ".join(intro_lines[:3])[:400]
    topic = storage.create_topic(
        slug=_slugify(title),
        title=title.strip(),
        domain=domain if domain in CS_DOMAINS else "Computer Science Fundamentals",
        characteristics=[c for c in characteristics if c in TOPIC_CHARACTERISTICS]
        or ["Conceptual", "Mechanistic"],
        description=topic_desc,
        difficulty=difficulty,
        source_status=source_status,
        reference_docs=ref_docs,
        capstone_questions=capstone_qs,
    )
    tid = topic["id"]

    unit_count = 0
    prev_root_cid: str | None = None
    for root_idx, ch in enumerate(chapters):
        ch_num = int(ch.get("chapter_num") or (root_idx + 1))
        ch_raw_title = str(ch["title"]).strip()
        is_standalone = bool(ch.get("standalone_bullet"))
        unit_title = (
            ch_raw_title
            if is_standalone or re.match(r"^(?:ch\s*\d+|第\s*\d+\s*章)", ch_raw_title, re.IGNORECASE)
            else f"Ch{ch_num} · {ch_raw_title}"
        )
        sub_items = list(ch.get("concepts") or [])
        child_names = "、".join(str(x["title"])[:60] for x in sub_items)
        root_summary = str(ch.get("summary") or "").strip() or (
            f"統整「{ch_raw_title}」的核心脈絡與全局架構，涵蓋子單元：{child_names}。"
            if sub_items
            else ""
        )

        root_unit = storage.add_concept(
            topic_id=tid,
            parent_concept_id=None,
            depth=0,
            chapter_num=ch_num,
            chapter_title=ch_raw_title,
            order_idx=root_idx,
            title=unit_title[:160],
            summary=root_summary,
            depends_on=[prev_root_cid] if prev_root_cid else [],
            difficulty=difficulty,
            source_status=source_status,
        )
        unit_count += 1

        child_ids: list[str] = []
        prev_sub_cid: str | None = None
        for sub_idx, con in enumerate(sub_items):
            sub_created = storage.add_concept(
                topic_id=tid,
                parent_concept_id=root_unit["id"],
                depth=1,
                chapter_num=ch_num,
                chapter_title=ch_raw_title,
                order_idx=sub_idx,
                title=str(con["title"])[:160],
                summary=str(con.get("summary") or ""),
                depends_on=[prev_sub_cid] if prev_sub_cid else [],
                difficulty=difficulty,
                source_status=source_status,
            )
            prev_sub_cid = sub_created["id"]
            child_ids.append(sub_created["id"])
            unit_count += 1

        if child_ids:
            deps = ([prev_root_cid] if prev_root_cid else []) + child_ids
            storage.update_concept(root_unit["id"], {"depends_on": deps})
        prev_root_cid = root_unit["id"]

    # If user created a brand new topic with no outline yet, seed a starter root Learning Unit
    if unit_count == 0:
        storage.add_concept(
            topic_id=tid,
            parent_concept_id=None,
            depth=0,
            chapter_num=1,
            chapter_title="",
            order_idx=0,
            title=f"Ch1 · {title.strip()} 核心概念與定位",
            summary="請使用「診斷前置」或「建立學習路線」讓導師為你展開完整學習單元樹（生成後可隨時手動編輯或遞迴展開子單元）。",
            difficulty=difficulty,
            source_status="ai_draft_unverified",
        )

    return storage.get_topic_detail(tid)  # type: ignore[return-value]
