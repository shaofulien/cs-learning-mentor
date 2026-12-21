"""Comprehensive backend tests for CS Learning Mentor OS."""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import pytest

from cs_mentor.acp_client import AcpError, SandboxedAcpWorker, build_deny_permission_response
from cs_mentor.course_loader import ensure_builtin_courses, import_markdown_outline
from cs_mentor.mentor_engine import (
    RECENT_MESSAGES_BOUND,
    build_teacher_prompt,
    extract_interactive_widgets,
    extract_json_object,
    infer_active_pedagogical_command,
)
from cs_mentor.models import (
    AssessorOutput,
    DimensionAssessment,
    MisconceptionFinding,
    SuggestedSubunit,
)
from cs_mentor.server import DEFAULT_COURSES_DIR, create_app
from cs_mentor.srs import (
    clamp_dimension_delta,
    compute_dimension_weights,
    compute_next_review,
    compute_retention_score,
)
from cs_mentor.storage import MentorStorage


class FakeAcpWorker(SandboxedAcpWorker):
    """Deterministic fake ACP worker for fast isolated API tests."""

    def __init__(self, sandbox_dir: Path, label: str, reply_fn):
        super().__init__(sandbox_dir=sandbox_dir, label=label)
        self._reply_fn = reply_fn
        self.calls: list[dict[str, Any]] = []

    @property
    def alive(self) -> bool:
        return True

    async def close(self) -> None:
        pass

    async def run_prompt(
        self,
        *,
        prompt_text: str,
        model: str,
        on_delta=None,
        idle_timeout_sec: float = 90.0,
        max_timeout_sec: float = 240.0,
    ) -> tuple[str, str]:
        self.calls.append({"prompt": prompt_text, "model": model})
        text = self._reply_fn(prompt_text, model)
        if on_delta:
            await on_delta("text", text[:40])
            await on_delta("text", text[40:])
        return text, "thinking..."


# ---------------------------------------------------------------------------
# 1. Security: ACP Permission Auto-Deny Tests (Red Fix #1)
# ---------------------------------------------------------------------------

def test_permission_auto_deny_prefers_reject_always():
    res = build_deny_permission_response(
        {
            "options": [
                {"optionId": "allow_once", "kind": "allow_once"},
                {"optionId": "reject_once", "kind": "reject_once"},
                {"optionId": "reject_always", "kind": "reject_always"},
            ]
        }
    )
    assert res == {"outcome": {"outcome": "selected", "optionId": "reject_always"}}


def test_permission_auto_deny_falls_back_to_cancelled():
    res = build_deny_permission_response(
        {"options": [{"optionId": "allow_once", "kind": "allow_once"}]}
    )
    assert res == {"outcome": {"outcome": "cancelled"}}


async def test_acp_worker_denies_agent_permission_request(tmp_path: Path):
    worker = SandboxedAcpWorker(sandbox_dir=tmp_path / "sb", label="sec-test")
    sent: list[dict[str, Any]] = []

    async def fake_send(obj: dict[str, Any]) -> None:
        sent.append(obj)

    worker._send = fake_send  # type: ignore[method-assign]
    await worker._handle_agent_request(
        42,
        "session/request_permission",
        {
            "toolCall": {"name": "run_shell"},
            "options": [
                {"optionId": "a1", "kind": "allow_once"},
                {"optionId": "r1", "kind": "reject_once"},
            ],
        },
    )
    assert worker.denied_permission_count == 1
    assert sent[0]["id"] == 42
    assert sent[0]["result"] == {"outcome": {"outcome": "selected", "optionId": "r1"}}


# ---------------------------------------------------------------------------
# 2. Deterministic SRS, Retention & Adaptive Weights (Red Fix #2 & Orange #3)
# ---------------------------------------------------------------------------

def test_srs_intervals_progression_and_reset():
    now = datetime(2026, 12, 18, 12, 0, tzinfo=timezone.utc)
    # Step 0, recall >= 3 -> Step 1 (Day 3)
    s1, iv1, dt1 = compute_next_review(0, 1, 3, now=now)
    assert (s1, iv1) == (1, 3)
    assert dt1.startswith("2026-12-21")

    # Step 1, recall == 2 -> stays Step 1 (Day 3)
    s2, iv2, _ = compute_next_review(1, 3, 2, now=now)
    assert (s2, iv2) == (1, 3)

    # Step 3 (Day 14), recall <= 1 -> resets Step 0 (Day 1)
    s3, iv3, dt3 = compute_next_review(3, 14, 1, now=now)
    assert (s3, iv3) == (0, 1)
    assert dt3.startswith("2026-12-19")


def test_deterministic_retention_score():
    now = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
    assert compute_retention_score([]) == 0
    # 1 pass at Day 1 -> retention 1
    logs1 = [{"recall_score": 3, "interval_days": 1, "elapsed_days": 1.0, "created_at": "2026-12-19T00:00:00+00:00"}]
    assert compute_retention_score(logs1, now=now) == 1
    # Pass at Day 7 -> retention 3
    logs3 = logs1 + [
        {"recall_score": 3, "interval_days": 3, "elapsed_days": 3.0, "created_at": "2026-12-22T00:00:00+00:00"},
        {"recall_score": 4, "interval_days": 7, "elapsed_days": 7.0, "created_at": "2026-12-29T00:00:00+00:00"},
    ]
    assert compute_retention_score(logs3, now=now) == 3
    # Pass at Day 14 with score 4 -> retention 4
    logs4 = logs3 + [
        {"recall_score": 4, "interval_days": 14, "elapsed_days": 14.0, "created_at": "2027-01-12T00:00:00+00:00"},
    ]
    assert compute_retention_score(logs4, now=datetime(2027, 1, 13, tzinfo=timezone.utc)) == 4
    # Failed review resets retention to 0
    logs_fail = logs4 + [
        {"recall_score": 1, "interval_days": 1, "elapsed_days": 15.0, "created_at": "2027-01-27T00:00:00+00:00"},
    ]
    assert compute_retention_score(logs_fail, now=datetime(2027, 1, 28, tzinfo=timezone.utc)) == 0


def test_adaptive_weights_differ_by_characteristics():
    w_math = compute_dimension_weights(["Mathematical", "Algorithmic"])
    w_arch = compute_dimension_weights(["Architectural", "Mechanistic", "Systems-oriented"])
    assert abs(sum(w_math.values()) - 1.0) < 1e-3
    assert abs(sum(w_arch.values()) - 1.0) < 1e-3
    assert w_math["analytical"] > w_arch["analytical"]
    assert w_arch["mechanism"] > w_math["mechanism"]


def test_assessor_clamp_and_evidence_grounding():
    user_msg = "因為下游 ATREADY 拉低成 0，所以上游 ETM 會遭遇反壓卡住。"
    # Valid quote, proposed jump 0 -> 4 must clamp to +1 (= 1)
    score, clamped, valid = clamp_dimension_delta(0, 4, "下游 ATREADY 拉低成 0", user_msg)
    assert (score, clamped, valid) == (1, True, True)
    # Fabricated quote not in user message must be rejected completely
    score2, clamped2, valid2 = clamp_dimension_delta(1, 2, "我非常了解 CATU 頁表映射", user_msg)
    assert (score2, clamped2, valid2) == (1, False, False)


# ---------------------------------------------------------------------------
# 3. Course Pack Loader, Storage Atomicity & Audit Veto Rollback
# ---------------------------------------------------------------------------

def test_coresight_yaml_pack_and_markdown_import(tmp_path: Path):
    storage = MentorStorage(tmp_path / "mentor.db")
    loaded = ensure_builtin_courses(storage, DEFAULT_COURSES_DIR)
    assert "coresight-stage1-hw" in loaded

    detail = storage.get_topic_detail("coresight-stage1-hw")
    assert detail is not None
    assert detail["source_status"] == "verified_pack"
    assert len(detail["prerequisites"]) == 4
    assert len(detail["concepts"]) >= 16
    assert len(detail["reference_docs"]) == 4
    assert len(detail["capstone_questions"]) == 4
    assert len(detail["widgets"]) == 4
    # Verify Armv8.4 & CTI 32-channel accuracy notes exist in seeded content
    all_text = " ".join(
        c["summary"] + " " + " ".join(c["core_mechanisms"]) for c in detail["concepts"]
    )
    assert "FEAT_Debugv8p4" in all_text
    assert "32" in all_text

    # Test generic Markdown outline import through same pipeline
    md_topic = import_markdown_outline(
        storage,
        title="Raft 共識演算法",
        domain="Distributed Systems",
        characteristics=["Algorithmic", "Systems-oriented"],
        outline_markdown=(
            "第 1 章：Leader Election\n"
            "* Election Timeout：隨機逾時避免 Split Vote\n"
            "* Term 與 Majority Quorum：多數決保證唯一領導者\n"
            "第 2 章：Log Replication\n"
            "* AppendEntries RPC：日誌一致性檢查與提交索引\n"
        ),
    )
    assert md_topic["source_status"] == "user_outline"
    # 2 top-level L0 Learning Units (Ch1, Ch2) + 3 L1 child Learning Units = 5 unified units
    assert len(md_topic["concepts"]) == 5
    roots = [c for c in md_topic["concepts"] if c["parent_concept_id"] is None]
    children = [c for c in md_topic["concepts"] if c["parent_concept_id"] is not None]
    assert len(roots) == 2 and all(r["depth"] == 0 for r in roots)
    assert roots[0]["title"].startswith("Ch1 · Leader Election")
    assert len(children) == 3 and all(ch["depth"] == 1 for ch in children)
    storage.close()


def test_assessor_apply_and_veto_rollback(tmp_path: Path):
    storage = MentorStorage(tmp_path / "mentor.db")
    ensure_builtin_courses(storage, DEFAULT_COURSES_DIR)
    detail = storage.get_topic_detail("coresight-stage1-hw")
    assert detail
    tid = detail["id"]
    cid = detail["concepts"][3]["id"]  # Ch2 ATB Handshake
    msg = storage.add_message(topic_id=tid, concept_id=cid, role="user", content="ATVALID=1 且 ATREADY=1 才完成握手")

    assessment = AssessorOutput(
        should_update=True,
        summary="掌握握手條件但尚未提反壓後果",
        dimension_updates=[
            DimensionAssessment(
                dimension="mechanism",
                score=4,  # should be clamped 0 -> 1!
                evidence_quote="ATVALID=1 且 ATREADY=1 才完成握手",
                reasoning="正確說明握手條件",
            )
        ],
        new_misconceptions=[
            MisconceptionFinding(
                description="尚未說明 ATREADY=0 時 FIFO 溢位機制",
                evidence_quote="ATVALID=1 且 ATREADY=1",
            )
        ],
        recommended_stage="explained",  # unread -> clamped to read (+1 step)
    )
    audit = storage.apply_assessor_output(
        topic_id=tid,
        concept_id=cid,
        message_id=msg["id"],
        user_message=msg["content"],
        command="feynman_check",
        assessor_model="gemini-4-hydrogen-medium",
        assessment=assessment,
    )
    assert audit["status"] == "applied"
    assert audit["applied_changes"]["dimension_updates"][0]["new_score"] == 1
    assert audit["applied_changes"]["dimension_updates"][0]["clamped"] is True
    assert audit["applied_changes"]["stage_change"] == {"from": "unread", "to": "read"}
    assert len(storage.list_misconceptions(tid)) == 1

    # Now Veto -> must cleanly roll back score, stage, and misconception!
    vetoed = storage.veto_audit(audit["id"])
    assert vetoed and vetoed["status"] == "vetoed"
    con_after = storage.get_concept(cid)
    assert con_after and con_after["stage"] == "unread"
    assert con_after["dimension_scores"]["mechanism"]["score"] == 0
    assert len(storage.list_misconceptions(tid)) == 0
    storage.close()


# ---------------------------------------------------------------------------
# 4. Full FastAPI Integration Tests (Auth, Rate Limit, Chat SSE, SRS, Export)
# ---------------------------------------------------------------------------

async def test_api_end_to_end_flow(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("CS_MENTOR_USERNAME", "shaofu")
    monkeypatch.setenv("CS_MENTOR_PASSWORD", "test-pass-1234")

    t_worker = FakeAcpWorker(
        tmp_path / "sb_t",
        "teacher",
        lambda p, m: (
            "你講對了 ATVALID/ATREADY 的基本條件！\n\n"
            "```mermaid\nflowchart LR\n  ETM --> Funnel --> ETR\n```\n\n"
            "追問：如果 ETR 暫時把 `ATREADY` 拉低 10 個週期，上游 ETM 會發生什麼事？"
        ),
    )
    a_worker = FakeAcpWorker(
        tmp_path / "sb_a",
        "assessor",
        lambda p, m: (
            '{"should_update": true, "summary": "正確掌握 ATVALID 與 ATREADY 同步握手", '
            '"dimension_updates": [{"dimension": "mechanism", "score": 3, '
            '"evidence_quote": "ATVALID 跟 ATREADY 同時為 1", "reasoning": "精準講出握手條件"}], '
            '"new_misconceptions": [], "resolved_misconception_ids": [], '
            '"new_unresolved_questions": [], "recommended_stage": "understood", '
            '"recommended_difficulty": null, "review_recall_score": 3, "prerequisite_updates": []}'
        ),
    )

    app = create_app(
        data_dir=tmp_path / "data",
        courses_dir=DEFAULT_COURSES_DIR,
        teacher_worker=t_worker,
        assessor_worker=a_worker,
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # Unauthenticated request rejected
        r = await client.get("/api/topics")
        assert r.status_code == 401

        # Brute-force rate limit test on separate IP
        for _ in range(8):
            bad = await client.post(
                "/api/auth/login",
                json={"username": "shaofu", "password": "wrong"},
                headers={"X-Forwarded-For": "203.0.113.99"},
            )
            assert bad.status_code == 401
        blocked = await client.post(
            "/api/auth/login",
            json={"username": "shaofu", "password": "test-pass-1234"},
            headers={"X-Forwarded-For": "203.0.113.99"},
        )
        assert blocked.status_code == 429

        # Legitimate login
        ok = await client.post(
            "/api/auth/login",
            json={"username": "shaofu", "password": "test-pass-1234"},
            headers={"X-Forwarded-For": "127.0.0.1"},
        )
        assert ok.status_code == 200

        # List seeded topics
        topics = (await client.get("/api/topics")).json()["topics"]
        assert len(topics) == 1
        tid = topics[0]["id"]
        detail = (await client.get(f"/api/topics/{tid}")).json()["topic"]
        cid = detail["concepts"][3]["id"]

        # Stream a chat turn (Teacher SSE + background Assessor)
        async with client.stream(
            "POST",
            "/api/chat/stream",
            json={
                "topic_id": tid,
                "concept_id": cid,
                "command": "review",
                "message": "當 ATVALID 跟 ATREADY 同時為 1 時，ATB 資料才算交接完成。",
                "closed_book": True,
            },
        ) as resp:
            assert resp.status_code == 200
            body = await resp.aread()
            text = body.decode("utf-8")
            assert "event: text_delta" in text
            assert "event: done" in text

        # Let background Assessor task finish
        await asyncio.sleep(0.15)
        audits = (await client.get(f"/api/topics/{tid}/audits")).json()["audits"]
        assert len(audits) == 1
        assert audits[0]["status"] == "applied"
        assert audits[0]["applied_changes"]["dimension_updates"][0]["new_score"] == 1
        # Review mode also deterministically recorded SRS + Retention!
        assert audits[0]["applied_changes"]["review_recorded"]["retention_score"] == 1

        # Markdown export works
        md_resp = await client.get(f"/api/topics/{tid}/export")
        assert md_resp.status_code == 200
        assert "ARM CoreSight Stage 1" in md_resp.text

        # Widget extraction utility check
        extracted = extract_interactive_widgets(
            "說明\n```interactive-widget\n<!doctype html><html><title>ATB Demo</title><body>hi</body></html>\n```"
        )
        assert len(extracted) == 1 and extracted[0]["title"] == "ATB Demo"
        assert extract_json_object('```json\n{"a": 1}\n```') == {"a": 1}


def test_unbounded_recursive_subunit_spawning_and_suggested_subunits(tmp_path: Path):
    storage = MentorStorage(tmp_path / "mentor.db")
    ensure_builtin_courses(storage, DEFAULT_COURSES_DIR)
    detail = storage.get_topic_detail("coresight-stage1-hw")
    assert detail
    tid = detail["id"]
    root = detail["concepts"][0]  # Ch1 L0 Root Learning Unit (depth 0)
    assert root["depth"] == 0 and root["parent_concept_id"] is None
    assert root["title"].startswith("Ch1 · ")

    # Recursively expand 4 levels deep (no arbitrary cap!)
    cur = root
    created_ids = []
    for lvl in range(1, 5):
        child = storage.spawn_subunit(
            cur["id"],
            title=f"遞迴子單元 L{lvl}",
            summary=f"第 {lvl} 層展開的同級單元",
            reason="測試無限遞迴展開",
        )
        assert child["parent_concept_id"] == cur["id"]
        assert child["depth"] == lvl
        assert child["stage"] == "unread"
        # Parent now records dependency on the newly spawned child
        parent_refreshed = storage.get_concept(cur["id"])
        assert parent_refreshed and child["id"] in parent_refreshed["depends_on"]
        created_ids.append(child["id"])
        cur = child

    # Assessor suggesting a subunit even when should_update=False
    msg = storage.add_message(
        topic_id=tid,
        concept_id=root["id"],
        role="user",
        content="等等，我其實不懂什麼是時脈上升緣取樣？",
    )
    audit = storage.apply_assessor_output(
        topic_id=tid,
        concept_id=root["id"],
        message_id=msg["id"],
        user_message=msg["content"],
        command="free",
        assessor_model="gemini-4-hydrogen-medium",
        assessment=AssessorOutput(
            should_update=False,
            summary="學習者詢問底層時脈上升緣基礎觀念",
            suggested_subunits=[
                SuggestedSubunit(
                    title="時脈上升緣與同步取樣",
                    summary="理解正緣觸發正反器如何在時脈邊緣鎖存訊號",
                    reason="學習者主動提出對此前置基礎不熟悉",
                    evidence_quote="不懂什麼是時脈上升緣取樣",
                ),
                SuggestedSubunit(
                    title="假造無證據建議",
                    summary="應被攔截",
                    reason="無原話根據",
                    evidence_quote="這句話根本沒出現過",
                ),
            ],
        ),
    )
    assert audit["status"] == "applied"
    subs = audit["applied_changes"]["suggested_subunits"]
    assert len(subs) == 1
    assert subs[0]["title"] == "時脈上升緣與同步取樣"

    # Deleting L1 cascades cleanly to L2..L4 and cleans root depends_on
    assert storage.delete_concept(created_ids[0]) is True
    for cid in created_ids:
        assert storage.get_concept(cid) is None
    root_after = storage.get_concept(root["id"])
    assert root_after and created_ids[0] not in root_after["depends_on"]
    storage.close()


async def test_acp_transient_failure_self_heals_and_long_subunit_paste_succeeds(
    tmp_path: Path, monkeypatch
):
    # 1. Verify SandboxedAcpWorker retries once on transient startup failure before emitting text
    worker = SandboxedAcpWorker(sandbox_dir=tmp_path / "sb_retry", label="retry-test")
    attempts = {"count": 0, "closed": 0}

    async def fake_close() -> None:
        attempts["closed"] += 1

    async def fake_once(**kwargs) -> tuple[str, str]:
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise AcpError("Failed to start Antigravity conversation")
        return "成功重連並回答", "thoughts"

    worker.close = fake_close  # type: ignore[method-assign]
    worker._run_prompt_once = fake_once  # type: ignore[method-assign]

    text, thoughts = await worker.run_prompt(prompt_text="hi", model="gemini-4-neon-high")
    assert text == "成功重連並回答"
    assert attempts["count"] == 2
    assert attempts["closed"] == 1

    # 2. Verify API accepts HEAD /api/health, long pasted subunit titles (>160 chars), and single message delete
    monkeypatch.setenv("CS_MENTOR_USERNAME", "shaofu")
    monkeypatch.setenv("CS_MENTOR_PASSWORD", "test-pass-1234")
    t_worker = FakeAcpWorker(tmp_path / "sb_t2", "teacher", lambda p, m: "ok")
    a_worker = FakeAcpWorker(tmp_path / "sb_a2", "assessor", lambda p, m: '{"should_update": false}')
    app = create_app(
        data_dir=tmp_path / "data2",
        courses_dir=DEFAULT_COURSES_DIR,
        teacher_worker=t_worker,
        assessor_worker=a_worker,
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        head_res = await client.head("/api/health")
        assert head_res.status_code == 200

        await client.post(
            "/api/auth/login",
            json={"username": "shaofu", "password": "test-pass-1234"},
        )
        topics = (await client.get("/api/topics")).json()["topics"]
        tid = topics[0]["id"]
        detail = (await client.get(f"/api/topics/{tid}")).json()["topic"]
        parent_cid = detail["concepts"][0]["id"]

        long_paste = (
            "補充一個規格事實：在 ARM ADI 架構裡，DP 的控制暫存器（CTRL/STAT）甚至內建了 "
            "CDBGPWRUPREQ / CDBGPWRUPACK 這組握手訊號，讓外部探針可以主動向晶片的電源管理單元請求"
            "把 Debug Power Domain 打開，完全不需要靠 CPU 幫忙開電；同時還需要確認獨立的 Reset 與 Clock 網域。"
        )
        assert len(long_paste) > 160
        sub_res = await client.post(
            f"/api/concepts/{parent_cid}/subunits",
            json={"title": long_paste, "reason": "想弄懂這整段硬體電源與時脈重置握手關係" * 15},
        )
        assert sub_res.status_code == 200
        created_sub = sub_res.json()["concept"]
        assert len(created_sub["title"]) <= 140
        assert "CDBGPWRUPREQ" in created_sub["summary"]

        # Single message delete endpoint
        msg = app.state.storage.add_message(
            topic_id=tid, concept_id=parent_cid, role="mentor", content="離線自檢模式測試"
        )
        del_res = await client.delete(f"/api/messages/{msg['id']}")
        assert del_res.status_code == 200
        assert app.state.storage.get_message(msg["id"]) is None


def test_legacy_chapter_to_unit_migration_is_idempotent_and_lossless(tmp_path: Path):
    db_file = tmp_path / "legacy_v1.db"
    st = MentorStorage(db_file)
    topic = st.create_topic(
        slug="legacy-tree",
        title="test: binary tree",
        domain="Algorithms and Data Structures",
        characteristics=["Conceptual", "Algorithmic"],
    )
    tid = topic["id"]
    # Simulate legacy v1 flat concepts grouped only by chapter_num / chapter_title
    c1 = st.add_concept(
        topic_id=tid,
        parent_concept_id=None,
        depth=0,
        chapter_num=1,
        chapter_title="二元樹的定義、術語與結構性質",
        order_idx=0,
        title="節點結構與基本術語",
        summary="Root, Leaf, Degree, Depth",
    )
    c2 = st.add_concept(
        topic_id=tid,
        parent_concept_id=None,
        depth=0,
        chapter_num=1,
        chapter_title="二元樹的定義、術語與結構性質",
        order_idx=1,
        title="特殊形態與數學性質",
        summary="Full / Complete Binary Tree",
    )
    sub = st.spawn_subunit(c1["id"], title="Height vs Depth 定義差異", reason="釐清 0-indexed 與 1-indexed")
    st.add_message(topic_id=tid, concept_id=c1["id"], role="user", content="原本的學習對話紀錄")
    st.set_dimension_score(
        topic_id=tid,
        concept_id=c1["id"],
        dimension="conceptual",
        score=3,
        evidence_quote="原本的證據",
        reasoning="原本的分數",
        source="assessor",
    )
    # Remove v2 migration marker to simulate upgrading an existing v1 database
    with st._lock:
        st._conn.execute("DELETE FROM settings WHERE key='unit_tree_v2_migrated'")
        st._conn.commit()
    st.close()

    # Re-open -> automatic migration promotes Ch1 to a first-class L0 Learning Unit
    st2 = MentorStorage(db_file)
    units = st2.list_concepts(tid)
    assert len(units) == 4
    ch1_unit = units[0]
    assert ch1_unit["depth"] == 0 and ch1_unit["parent_concept_id"] is None
    assert ch1_unit["title"] == "Ch1 · 二元樹的定義、術語與結構性質"

    c1_after = st2.get_concept(c1["id"])
    c2_after = st2.get_concept(c2["id"])
    sub_after = st2.get_concept(sub["id"])
    assert c1_after and c1_after["parent_concept_id"] == ch1_unit["id"] and c1_after["depth"] == 1
    assert c2_after and c2_after["parent_concept_id"] == ch1_unit["id"] and c2_after["depth"] == 1
    assert sub_after and sub_after["parent_concept_id"] == c1["id"] and sub_after["depth"] == 2
    assert c1_after["dimension_scores"]["conceptual"]["score"] == 3
    assert len(st2.list_messages(tid, concept_id=c1["id"])) == 1
    st2.close()

    # Re-open a third time -> strictly idempotent (still 4 units, no duplicate Ch1)
    st3 = MentorStorage(db_file)
    assert len(st3.list_concepts(tid)) == 4
    st3.close()


async def test_multiple_feynman_notes_crud_and_legacy_migration(tmp_path: Path, monkeypatch):
    # 1. Verify legacy single `feynman_note` row auto-migrates into `feynman_notes` on startup
    db_file = tmp_path / "notes_mig.db"
    st = MentorStorage(db_file)
    tp = st.create_topic(
        slug="notes-test",
        title="Notes Test",
        domain="Computer Architecture",
        characteristics=["Conceptual"],
    )
    con = st.add_concept(
        topic_id=tp["id"],
        title="ATB Handshake",
        summary="VALID / READY",
    )
    with st._lock:
        st._conn.execute(
            "UPDATE concepts SET feynman_note=?, feynman_notes_json='[]' WHERE id=?",
            ("雙向交握不掉包\n只有當 ATVALID 與 ATREADY 同時為 1 時才完成轉移。", con["id"]),
        )
        st._conn.commit()
    st.close()

    st2 = MentorStorage(db_file)
    con_after = st2.get_concept(con["id"])
    assert con_after is not None
    assert len(con_after["feynman_notes"]) == 1
    assert con_after["feynman_notes"][0]["title"] == "雙向交握不掉包"
    assert "ATREADY" in con_after["feynman_notes"][0]["content"]
    st2.close()

    # 2. Verify REST endpoints for creating, updating, deleting multiple notes + Markdown export
    monkeypatch.setenv("CS_MENTOR_USERNAME", "shaofu")
    monkeypatch.setenv("CS_MENTOR_PASSWORD", "test-pass-1234")
    t_worker = FakeAcpWorker(tmp_path / "sb_nt", "teacher", lambda p, m: "ok")
    a_worker = FakeAcpWorker(tmp_path / "sb_na", "assessor", lambda p, m: '{"should_update": false}')
    app = create_app(
        data_dir=tmp_path / "data_notes",
        courses_dir=DEFAULT_COURSES_DIR,
        teacher_worker=t_worker,
        assessor_worker=a_worker,
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        await client.post(
            "/api/auth/login",
            json={"username": "shaofu", "password": "test-pass-1234"},
        )
        topics = (await client.get("/api/topics")).json()["topics"]
        tid = topics[0]["id"]
        detail = (await client.get(f"/api/topics/{tid}")).json()["topic"]
        cid = detail["concepts"][0]["id"]

        r1 = await client.post(
            f"/api/concepts/{cid}/notes",
            json={"title": "第一則白話筆記", "content": "用自己的話解釋硬體 trace 旁路。"},
        )
        assert r1.status_code == 200
        n1 = r1.json()["note"]
        assert n1["title"] == "第一則白話筆記"

        r2 = await client.post(
            f"/api/concepts/{cid}/notes",
            json={"title": "", "content": "第二則自動擷取標題\n詳細推導步驟 A -> B"},
        )
        assert r2.status_code == 200
        n2 = r2.json()["note"]
        assert n2["title"] == "第二則自動擷取標題"
        assert len(r2.json()["concept"]["feynman_notes"]) == 2

        upd = await client.patch(
            f"/api/concepts/{cid}/notes/{n1['id']}",
            json={"title": "第一則白話筆記（修訂）", "content": "更新後的完整內容"},
        )
        assert upd.status_code == 200
        assert upd.json()["note"]["title"] == "第一則白話筆記（修訂）"

        exp = await client.get(f"/api/topics/{tid}/export")
        assert exp.status_code == 200
        assert "1. **第一則白話筆記（修訂）**" in exp.text
        assert "2. **第二則自動擷取標題**" in exp.text

        rem = await client.delete(f"/api/concepts/{cid}/notes/{n1['id']}")
        assert rem.status_code == 200
        remaining = rem.json()["concept"]["feynman_notes"]
        assert len(remaining) == 1
        assert remaining[0]["id"] == n2["id"]


async def test_pwa_manifest_service_worker_and_icons_served_properly(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("CS_MENTOR_USERNAME", "shaofu")
    monkeypatch.setenv("CS_MENTOR_PASSWORD", "test-pass-1234")
    t_worker = FakeAcpWorker(tmp_path / "sb_pt", "teacher", lambda p, m: "ok")
    a_worker = FakeAcpWorker(tmp_path / "sb_pa", "assessor", lambda p, m: '{"should_update": false}')
    app = create_app(
        data_dir=tmp_path / "data_pwa",
        courses_dir=DEFAULT_COURSES_DIR,
        teacher_worker=t_worker,
        assessor_worker=a_worker,
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        html_res = await client.get("/")
        assert html_res.status_code == 200
        assert "no-store" in html_res.headers.get("cache-control", "")
        assert 'rel="manifest" href="/manifest.webmanifest' in html_res.text
        assert 'rel="apple-touch-icon"' in html_res.text

        mf_res = await client.get("/manifest.webmanifest")
        assert mf_res.status_code == 200
        assert "application/manifest+json" in mf_res.headers.get("content-type", "")
        mf = mf_res.json()
        assert mf["display"] == "standalone"
        assert mf["short_name"] == "CS Mentor"
        assert any(i["sizes"] == "192x192" for i in mf["icons"])
        assert any(i["sizes"] == "512x512" and i.get("purpose") == "any" for i in mf["icons"])
        assert any(i["sizes"] == "512x512" and i.get("purpose") == "maskable" for i in mf["icons"])

        sw_res = await client.get("/sw.js")
        assert sw_res.status_code == 200
        assert "javascript" in sw_res.headers.get("content-type", "")
        assert "no-store" in sw_res.headers.get("cache-control", "")
        assert sw_res.headers.get("service-worker-allowed") == "/"

        for icon_path in (
            "/pwa-192x192.png",
            "/pwa-512x512.png",
            "/pwa-maskable-512x512.png",
            "/apple-touch-icon.png",
            "/favicon.svg",
        ):
            ir = await client.get(icon_path)
            assert ir.status_code == 200, icon_path
            assert len(ir.content) > 200


async def test_dynamic_unit_reparenting_subtree_depth_and_cycle_guard(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("CS_MENTOR_USERNAME", "shaofu")
    monkeypatch.setenv("CS_MENTOR_PASSWORD", "test-pass-1234")
    t_worker = FakeAcpWorker(tmp_path / "sb_mt", "teacher", lambda p, m: "ok")
    a_worker = FakeAcpWorker(tmp_path / "sb_ma", "assessor", lambda p, m: '{"should_update": false}')
    app = create_app(
        data_dir=tmp_path / "data_move",
        courses_dir=DEFAULT_COURSES_DIR,
        teacher_worker=t_worker,
        assessor_worker=a_worker,
    )
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        await client.post(
            "/api/auth/login",
            json={"username": "shaofu", "password": "test-pass-1234"},
        )
        topics = (await client.get("/api/topics")).json()["topics"]
        tid = topics[0]["id"]
        concepts = (await client.get(f"/api/topics/{tid}")).json()["topic"]["concepts"]
        ch1_l0 = next(c for c in concepts if c["depth"] == 0)
        u_l1 = next(c for c in concepts if c["parent_concept_id"] == ch1_l0["id"])

        # Create an L2 unit under u_l1
        u_l2 = (
            await client.post(
                f"/api/concepts/{u_l1['id']}/subunits",
                json={"title": "L2 中層機制單元", "reason": "建立 L2 目標子單元"},
            )
        ).json()["concept"]
        assert u_l2["depth"] == 2

        # Simulate asking a fine-grained question at L0 -> mistakenly spawned directly under L0 (depth 1)
        u_fine = (
            await client.post(
                f"/api/concepts/{ch1_l0['id']}/subunits",
                json={"title": "超細部暫存器位元握手細節", "reason": "在 L0 發問時直接產生的細部單元"},
            )
        ).json()["concept"]
        assert u_fine["depth"] == 1 and u_fine["parent_concept_id"] == ch1_l0["id"]

        # Give u_fine its own child (depth 2) to verify recursive subtree depth recalculation
        u_fine_child = (
            await client.post(
                f"/api/concepts/{u_fine['id']}/subunits",
                json={"title": "更細一層邊界條件", "reason": "子樹跟隨搬移測試"},
            )
        ).json()["concept"]
        assert u_fine_child["depth"] == 2

        # Move u_fine inside u_l2 -> u_fine becomes L3 and u_fine_child becomes L4!
        mv_res = await client.post(
            f"/api/concepts/{u_fine['id']}/move",
            json={"parent_concept_id": u_l2["id"], "position": "inside"},
        )
        assert mv_res.status_code == 200
        moved = mv_res.json()["concept"]
        all_after = {c["id"]: c for c in mv_res.json()["concepts"]}
        assert moved["parent_concept_id"] == u_l2["id"]
        assert moved["depth"] == 3
        assert all_after[u_fine_child["id"]]["depth"] == 4
        assert u_fine["id"] not in all_after[ch1_l0["id"]]["depends_on"]
        assert u_fine["id"] in all_after[u_l2["id"]]["depends_on"]

        # Cycle prevention: moving u_l2 inside its own descendant u_fine_child must return 400
        bad_cycle = await client.post(
            f"/api/concepts/{u_l2['id']}/move",
            json={"parent_concept_id": u_fine_child["id"], "position": "inside"},
        )
        assert bad_cycle.status_code == 400

        bad_self = await client.post(
            f"/api/concepts/{u_fine['id']}/move",
            json={"parent_concept_id": u_fine["id"], "position": "inside"},
        )
        assert bad_self.status_code == 400

        # Promote u_fine to top-level L0 and reorder it before ch1_l0
        to_root = await client.post(
            f"/api/concepts/{u_fine['id']}/move",
            json={"parent_concept_id": None, "position": "inside"},
        )
        assert to_root.status_code == 200
        assert to_root.json()["concept"]["depth"] == 0
        assert {c["id"]: c for c in to_root.json()["concepts"]}[u_fine_child["id"]]["depth"] == 1

        reorder = await client.post(
            f"/api/concepts/{u_fine['id']}/move",
            json={"position": "before", "anchor_concept_id": ch1_l0["id"]},
        )
        assert reorder.status_code == 200
        assert reorder.json()["concepts"][0]["id"] == u_fine["id"]


def test_subunit_reorganization_sanitizer_cycles_and_undo(tmp_path: Path):
    storage = MentorStorage(tmp_path / "mentor.db")
    topic = import_markdown_outline(
        storage,
        title="CoreSight 控制流測試",
        domain="Computer Architecture",
        characteristics=["Architectural", "Mechanistic"],
        outline_markdown=(
            "第 1 章：節點結構與基本術語\n"
            "* LAR 0xC5ACCE55 與版本演進：解鎖碼與 Armv8.4 差異\n"
            "* PIDR 位元組拼裝細節：JEP106 與 Part Number 位元欄位\n"
            "* 三種通道思維：Trace / Control / Trigger Path 全局分工\n"
            "* ROM Table 與元件身分證：透過 APB 掃描探索元件\n"
        ),
    )
    tid = topic["id"]
    concepts = storage.list_concepts(tid)
    ch1 = next(c for c in concepts if c["depth"] == 0)
    kids = [c for c in concepts if c["parent_concept_id"] == ch1["id"]]
    assert len(kids) == 4

    by_title = {c["title"].split("：")[0]: c for c in kids}
    u_lar = by_title["LAR 0xC5ACCE55 與版本演進"]
    u_pidr = by_title["PIDR 位元組拼裝細節"]
    u_paths = by_title["三種通道思維"]
    u_rom = by_title["ROM Table 與元件身分證"]

    # Propose reordering + depth nesting + deliberate cycle & unknown ID to test sanitizer
    u_cyc1 = storage.spawn_subunit(ch1["id"], title="循環測試 A", summary="A")
    u_cyc2 = storage.spawn_subunit(ch1["id"], title="循環測試 B", summary="B")
    u_omitted = storage.spawn_subunit(ch1["id"], title="未列出子單元（不得遺失）", summary="Keep me")

    res = storage.apply_subunit_reorganization(
        topic_id=tid,
        root_concept_id=ch1["id"],
        summary="先建立三種通道全局分工，再將細部暫存器收斂至對應子單元底下",
        proposed_items=[
            {"id": u_paths["id"], "parent_id": "ROOT", "order": 0},
            {"id": u_rom["id"], "parent_id": "ROOT", "order": 1},
            # Nest LAR under Paths (L2), and PIDR under ROM Table (L2)
            {"id": u_lar["id"], "parent_id": u_paths["id"], "order": 0},
            {"id": u_pidr["id"], "parent_id": u_rom["id"], "order": 0},
            # Malformed cycle A <-> B + unknown phantom ID
            {"id": u_cyc1["id"], "parent_id": u_cyc2["id"], "order": 2},
            {"id": u_cyc2["id"], "parent_id": u_cyc1["id"], "order": 3},
            {"id": "con_nonexistent_999", "parent_id": "ROOT", "order": 0},
        ],
    )
    assert res["total_subunits"] == 7
    assert res["changed_count"] >= 4
    assert res["reparented_count"] >= 2
    assert len(res["previous_layout"]) == 8  # ch1 + 7 descendants

    after_list = res["concepts"]
    assert len(after_list) == 8  # Zero unit loss (including u_omitted!)
    after_by_id = {c["id"]: c for c in after_list}

    assert after_by_id[u_paths["id"]]["parent_concept_id"] == ch1["id"]
    assert after_by_id[u_paths["id"]]["depth"] == 1
    assert after_by_id[u_paths["id"]]["order_idx"] == 0

    assert after_by_id[u_rom["id"]]["parent_concept_id"] == ch1["id"]
    assert after_by_id[u_rom["id"]]["depth"] == 1
    assert after_by_id[u_rom["id"]]["order_idx"] == 1

    assert after_by_id[u_lar["id"]]["parent_concept_id"] == u_paths["id"]
    assert after_by_id[u_lar["id"]]["depth"] == 2
    assert u_lar["id"] in after_by_id[u_paths["id"]]["depends_on"]

    assert after_by_id[u_pidr["id"]]["parent_concept_id"] == u_rom["id"]
    assert after_by_id[u_pidr["id"]]["depth"] == 2
    assert u_pidr["id"] in after_by_id[u_rom["id"]]["depends_on"]

    # Omitted unit was safely preserved under ch1
    assert after_by_id[u_omitted["id"]]["parent_concept_id"] == ch1["id"]

    # Cycle between u_cyc1 and u_cyc2 was deterministically broken (both reachable from ch1)
    for cid in (u_cyc1["id"], u_cyc2["id"]):
        cur = after_by_id[cid]["parent_concept_id"]
        hops = 0
        while cur != ch1["id"]:
            assert cur is not None and hops < 10
            cur = after_by_id[cur]["parent_concept_id"]
            hops += 1

    # 1-Click Undo restores exact original flat L1 structure & order!
    restored = storage.restore_subunit_layout(tid, res["previous_layout"])
    restored_by_id = {c["id"]: c for c in restored}
    assert restored_by_id[u_lar["id"]]["parent_concept_id"] == ch1["id"]
    assert restored_by_id[u_lar["id"]]["depth"] == 1
    assert restored_by_id[u_lar["id"]]["order_idx"] == 0
    assert restored_by_id[u_pidr["id"]]["parent_concept_id"] == ch1["id"]
    assert restored_by_id[u_pidr["id"]]["depth"] == 1
    storage.close()


async def test_api_auto_reorganize_subunits_and_restore(tmp_path: Path, monkeypatch):
    import json as _json

    monkeypatch.setenv("CS_MENTOR_USERNAME", "shaofu")
    monkeypatch.setenv("CS_MENTOR_PASSWORD", "test-pass-1234")

    t_worker = FakeAcpWorker(tmp_path / "sb_t", "teacher", lambda p, m: "ok")

    def fake_assessor_reply(prompt: str, _model: str) -> str:
        # Extract input subunit IDs from the prompt JSON block
        marker = "## 待重排子單元清單"
        idx = prompt.find("[", prompt.find(marker))
        end_idx = prompt.find("\n\n## 輸出格式", idx)
        arr = _json.loads(prompt[idx:end_idx].strip())
        # Reverse sibling order and nest the last item under the first item!
        first_id = arr[0]["id"]
        last_id = arr[-1]["id"]
        items = [{"id": last_id, "parent_id": first_id, "order": 0}]
        for order_i, entry in enumerate(reversed(arr[:-1])):
            items.append({"id": entry["id"], "parent_id": "ROOT", "order": order_i})
        return _json.dumps(
            {
                "summary": "已依概念深度將細部單元收斂至主幹單元底下並調整學習順序。",
                "items": items,
            },
            ensure_ascii=False,
        )

    a_worker = FakeAcpWorker(tmp_path / "sb_a", "assessor", fake_assessor_reply)
    app = create_app(
        data_dir=tmp_path / "data",
        courses_dir=DEFAULT_COURSES_DIR,
        teacher_worker=t_worker,
        assessor_worker=a_worker,
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        await client.post(
            "/api/auth/login",
            json={"username": "shaofu", "password": "test-pass-1234"},
        )
        topics = (await client.get("/api/topics")).json()["topics"]
        tid = topics[0]["id"]
        concepts = (await client.get(f"/api/topics/{tid}")).json()["topic"]["concepts"]
        ch1 = next(c for c in concepts if c["depth"] == 0)
        orig_subunits = [c for c in concepts if c["parent_concept_id"] == ch1["id"]]
        assert len(orig_subunits) >= 2

        reorg_resp = await client.post(f"/api/concepts/{ch1['id']}/reorganize-subunits")
        assert reorg_resp.status_code == 200
        body = reorg_resp.json()
        assert body["changed_count"] >= 2
        assert body["reparented_count"] >= 1
        assert len(body["previous_layout"]) > 0

        after_map = {c["id"]: c for c in body["concepts"]}
        assert after_map[orig_subunits[-1]["id"]]["parent_concept_id"] == orig_subunits[0]["id"]
        assert after_map[orig_subunits[-1]["id"]]["depth"] == 2

        # Restore layout via API
        undo_resp = await client.post(
            f"/api/topics/{tid}/restore-layout",
            json={"snapshot": body["previous_layout"]},
        )
        assert undo_resp.status_code == 200
        restored_map = {c["id"]: c for c in undo_resp.json()["concepts"]}
        assert restored_map[orig_subunits[-1]["id"]]["parent_concept_id"] == ch1["id"]
        assert restored_map[orig_subunits[-1]["id"]]["depth"] == 1


def test_feynman_convergence_anti_repeat_digest_and_stage_floor(tmp_path: Path):
    storage = MentorStorage(tmp_path / "mentor.db")
    ensure_builtin_courses(storage, DEFAULT_COURSES_DIR)
    detail = storage.get_topic_detail("coresight-stage1-hw")
    assert detail is not None
    tid = detail["id"]
    ch1 = detail["concepts"][0]
    cid = ch1["id"]

    # 1. Simulate 16 messages (> RECENT_MESSAGES_BOUND = 12) where turn #1 covered ROM Table + CIDR/PIDR
    storage.add_message(
        topic_id=tid,
        concept_id=cid,
        role="mentor",
        command="feynman_check",
        content="開場說明。\n👉 請問：ROM Table 跟每個元件尾端的 CIDR / PIDR 各自扮演什麼角色？",
    )
    storage.add_message(
        topic_id=tid,
        concept_id=cid,
        role="user",
        command="feynman_check",
        content="ROM Table entry 存 offset 跳到 4KB 空間，尾端 CIDR/PIDR 才是元件身分證",
    )
    for turn in range(2, 10):
        storage.add_message(
            topic_id=tid,
            concept_id=cid,
            role="mentor",
            command="feynman_check",
            content=f"肯定第 {turn - 1} 點。\n請問第 {turn} 個機制細節是什麼？",
        )
        storage.add_message(
            topic_id=tid,
            concept_id=cid,
            role="user",
            command="free",
            content=f"第 {turn} 輪用白話講清 LAR 與三種通道分工 #{turn}",
        )

    all_msgs = storage.list_messages(tid, concept_id=cid, limit=48)
    assert len(all_msgs) > RECENT_MESSAGES_BOUND

    # Active phase inference keeps 'feynman_check' when last mentor turn was 'feynman_check' and stage < explained
    storage.update_concept(cid, {"stage": "understood"})
    ch1_updated = storage.get_concept(cid)
    inferred = infer_active_pedagogical_command(
        explicit_cmd="free",
        user_message="外部 JTAG/DAP 不跑 runtime 軟體所以免解鎖放行",
        prior_messages=all_msgs[-3:-1],
        concept=ch1_updated,
    )
    assert inferred == "feynman_check"

    # Prompt retains earlier ROM Table Q&A in the anti-repeat digest + includes Feynman convergence check
    prompt_text, _ = build_teacher_prompt(
        topic=detail,
        concept=ch1_updated,
        recent_messages=all_msgs[-RECENT_MESSAGES_BOUND:],
        earlier_messages=all_msgs[:-RECENT_MESSAGES_BOUND],
        command="feynman_check",
        user_message="外部 JTAG/DAP 不跑 runtime 軟體所以免解鎖放行",
    )
    assert "嚴禁重複提問" in prompt_text
    assert "ROM Table" in prompt_text
    assert "CIDR / PIDR" in prompt_text
    assert "本單元費曼檢驗通過" in prompt_text

    # 2. Deterministic grounded stage floor: conceptual >= 3 & mechanism >= 3 & 0 active misconceptions
    # promotes 'understood' -> 'explained' even when Assessor omits recommended_stage, and Veto rolls it back!
    storage.set_dimension_score(
        topic_id=tid,
        concept_id=cid,
        dimension="conceptual",
        score=3,
        evidence_quote="三種通道分工",
        reasoning="已達 3 分",
        source="assessor",
    )
    storage.set_dimension_score(
        topic_id=tid,
        concept_id=cid,
        dimension="mechanism",
        score=2,
        evidence_quote="MMIO 誤寫防呆",
        reasoning="目前 2 分",
        source="assessor",
    )
    final_msg = storage.add_message(
        topic_id=tid,
        concept_id=cid,
        role="user",
        command="feynman_check",
        content="因為 System Register 走專屬指令而非一般記憶體位址，不會因野指標填錯位址而誤寫",
    )
    audit = storage.apply_assessor_output(
        topic_id=tid,
        concept_id=cid,
        message_id=final_msg["id"],
        user_message=final_msg["content"],
        command="feynman_check",
        assessor_model="gemini-4-hydrogen-medium",
        assessment=AssessorOutput(
            should_update=True,
            summary="完整說清 System Register 與 MMIO 風險差異",
            dimension_updates=[
                DimensionAssessment(
                    dimension="mechanism",
                    score=3,
                    evidence_quote="System Register 走專屬指令而非一般記憶體位址",
                    reasoning="獨立白話講清硬體保護機制",
                )
            ],
            recommended_stage=None,  # LLM forgot to fill recommended_stage!
        ),
    )
    assert audit["status"] == "applied"
    assert audit["applied_changes"]["stage_change"] == {
        "from": "understood",
        "to": "explained",
    }
    assert storage.get_concept(cid)["stage"] == "explained"

    # 1-click Veto still cleanly restores stage back to 'understood' and mechanism back to 2
    storage.veto_audit(audit["id"])
    rolled_back = storage.get_concept(cid)
    assert rolled_back["stage"] == "understood"
    assert rolled_back["dimension_scores"]["mechanism"]["score"] == 2
    storage.close()









# ---------------------------------------------------------------------------
# NotebookLM-style per-unit sources: fetch guard, chunking, researcher pipeline,
# teacher source grounding.
# ---------------------------------------------------------------------------

def test_source_fetch_ssrf_guard_doc_discovery_and_chunking():
    from cs_mentor.source_fetch import (
        FetchError,
        _decode_document,
        _resolve_public,
        assert_public_url,
        chunk_text,
        extract_html_text,
        find_document_links,
        looks_like_bot_challenge,
        pick_matching_pdf,
    )

    async def _blocked(url: str) -> bool:
        try:
            await assert_public_url(url)
            return False
        except FetchError:
            return True

    async def _proxy_blocked(host: str, port: int) -> bool:
        try:
            await _resolve_public(host, port)
            return False
        except FetchError:
            return True

    async def _run():
        assert await _blocked("http://127.0.0.1:8780/api/health")
        assert await _blocked("http://localhost/")
        assert await _blocked("http://10.0.0.5/")
        assert await _blocked("http://169.254.169.254/latest/meta-data")
        assert await _blocked("file:///etc/passwd")
        assert await _blocked("http://100.65.14.26:8780/")  # Tailscale CGNAT
        assert await _blocked("https://example.com:2222/")
        assert await _proxy_blocked("127.0.0.1", 443)
        assert await _proxy_blocked("localhost", 443)
        assert await _proxy_blocked("100.65.14.26", 443)
        assert await _proxy_blocked("example.com", 80)  # GuardProxy tunnels HTTPS only

    asyncio.run(_run())

    html = (
        "<html><head><title>APB Protocol</title><script>evil()</script></head><body>"
        "<nav>menu menu</nav><main><h2>Transfers</h2><p>" + ("PSEL selects the slave. " * 40) + "</p>"
        "<h2>Wait states</h2><p>" + ("PREADY LOW extends the access phase. " * 40) + "</p></main>"
        "<footer>copyright</footer></body></html>"
    )
    title, text = extract_html_text(html)
    assert title == "APB Protocol"
    assert "evil" not in text and "menu" not in text and "copyright" not in text
    chunks = chunk_text(text)
    assert len(chunks) >= 2
    assert {c["heading"] for c in chunks} >= {"Transfers", "Wait states"}

    # Generic standard document link discovery (no per-site hardcoding)
    landing = (
        '<html><head><title>Attention Is All You Need</title>'
        '<meta name="citation_pdf_url" content="/pdf/1706.03762.pdf"></head>'
        '<body><a href="/other.pdf">Unrelated</a>'
        '<a href="/static/999?token=" aria-label="Download: Attention Is All You Need">Download</a>'
        "</body></html>"
    )
    declared, pdfs = find_document_links(landing, "https://papers.example.org/abs/1706.03762")
    assert declared == ["https://papers.example.org/pdf/1706.03762.pdf"]
    assert pick_matching_pdf("Attention Is All You Need", pdfs) == "https://papers.example.org/static/999?token="

    # Anti-bot interstitials are detected and skipped, without false-positiving on real CS pages
    assert looks_like_bot_challenge("Making sure you're not a bot!", "Loading... Anubis could not load")
    assert looks_like_bot_challenge("Just a moment...", "Checking if the site connection is secure")
    assert not looks_like_bot_challenge("HTTP 403 and CAPTCHA Overview", "In web security, Access Denied is HTTP 403. " * 20)
    bot_html = b"<html><head><title>Making sure you're not a bot!</title></head><body>Anubis could not load</body></html>"
    try:
        _decode_document("https://example.org/x", "https://example.org/x", "text/html", bot_html, max_pdf_pages=10)
        raise AssertionError("challenge page should be rejected")
    except FetchError as exc:
        assert exc.blocked and "反機器人" in str(exc)


def test_unit_researcher_pipeline_and_teacher_source_grounding(tmp_path: Path):
    from cs_mentor.research import UnitResearcher
    from cs_mentor.source_fetch import FetchedDoc, FetchError

    storage = MentorStorage(tmp_path / "mentor.db")
    detail = import_markdown_outline(
        storage,
        title="AMBA 匯流排",
        domain="Digital Hardware",
        characteristics=["Mechanistic"],
        outline_markdown="## Ch1 APB\n- APB 握手與等待狀態",
        description="",
        difficulty="intermediate",
        source_status="user_outline",
    )
    concept = detail["concepts"][0]

    def reply(prompt: str, model: str) -> str:
        if "自動單元規格師" in prompt:
            return (
                '{"summary": "釐清 APB 兩拍握手（SETUP/ACCESS）與 PREADY 等待狀態的硬體控制流。", '
                '"scope_exclusions": ["不展開 AXI 亂序傳輸與多通道機制（留給其他匯流排單元）"], '
                '"core_mechanisms": ["SETUP 與 ACCESS 兩拍狀態機：PSEL/PENABLE 時序定義", "PREADY 反壓延長：低電位插入 wait state 的物理因果", "PSLVERR 錯誤回報：單拍回應與例外邊界"], '
                '"context_links": ["作為 AMBA 低速暫存器控制匯流排，與高速資料匯流排分工"], '
                '"common_misconceptions": ["誤以為 PENABLE 在 SETUP 拍就拉高"], '
                '"analogy": "像單線櫃檯點餐，喊號後等廚房亮燈才算交餐。"}'
            )
        if "來源研究員" in prompt:
            # Verify prompt is universal (no hard-coded site hacks) AND already carries the 4-part blueprint!
            assert "ihi0029" not in prompt.lower() and "bootlin" not in prompt.lower()
            assert "PREADY 反壓延長" in prompt
            assert "不展開 AXI 亂序傳輸" in prompt
            if "本輪避開" in prompt:
                return (
                    '{"queries": ["APB open pdf"], "candidates": ['
                    '{"url": "https://uni.example.edu/apb-notes", "title": "APB lecture", "tier": 2, "why": "課程講義"}]}'
                )
            return (
                '{"queries": ["AMBA APB PREADY"], "candidates": ['
                '{"url": "https://spec.example.org/apb", "title": "APB spec", "tier": 1, "why": "官方握手定義"},'
                '{"url": "https://forum.example.net/apb", "title": "APB 筆記", "tier": 4, "why": "討論貼文"},'
                '{"url": "https://walled.example.com/js-only", "title": "Walled page", "tier": 1, "why": "需登入"}]}'
            )
        assert "來源編輯" in prompt
        return (
            '{"selected": ["c1", "c2"], "sources": ['
            '{"label": "S1", "relevance": 3, "tier": 1, "note": "核心規格"},'
            '{"label": "S2", "relevance": 0, "tier": 4, "note": "內容空洞"},'
            '{"label": "S3", "relevance": 2, "tier": 2, "note": "課程補充"}]}'
        )

    async def fake_fetch(url: str, **_kw):
        if "walled.example.com" in url:
            raise FetchError("HTTP 403：網站拒絕自動化讀取", final_url=url, blocked=True)
        body = ("PREADY LOW inserts wait states while PSEL and PENABLE stay HIGH. " * 30)
        return FetchedDoc(url, url, "text/html", f"T {url[-3:]}", f"## Wait states\n\n{body}", "web")

    worker = FakeAcpWorker(tmp_path / "sb_r", "research", reply)
    events: list[dict[str, Any]] = []

    async def on_event(ev):
        events.append(ev)

    researcher = UnitResearcher(storage=storage, workers=[worker], on_event=on_event, fetcher=fake_fetch)

    async def _run():
        await researcher.research_unit(concept["id"], worker)

    asyncio.run(_run())

    sources = storage.list_unit_sources(concept["id"])
    ready = [s for s in sources if s["status"] == "ready"]
    # Round 1 got 2 sources + blocked domain → generic follow-up added the 3rd from an open site
    assert [s["domain"] for s in ready] == ["spec.example.org", "forum.example.net", "uni.example.edu"]
    assert ready[0]["label"] == "S1" and ready[0]["tier"] == 1 and ready[0]["enabled"]
    assert ready[1]["enabled"] is False and ready[1]["tier"] == 4  # relevance 0 auto-disabled
    assert ready[2]["tier"] == 2 and ready[2]["enabled"]
    assert all(s["status"] == "ready" for s in sources)  # agent-only: no manual_needed hints
    assert all(s["origin"] == "auto" for s in sources)
    job = storage.get_research_job(concept["id"])
    assert job and job["status"] == "done" and job["sources_added"] == 3
    research_statuses = {e["job"]["status"] for e in events if e.get("type") == "unit_research"}
    assert research_statuses >= {"specifying", "searching", "fetching", "selecting", "done"}
    assert any(e.get("type") == "unit_updated" and e.get("concept_id") == concept["id"] for e in events)
    updated_c = storage.get_concept(concept["id"])
    assert updated_c and updated_c["blueprint_status"] == "auto"
    assert len(updated_c["core_mechanisms"]) == 3
    assert "不展開 AXI 亂序傳輸" in updated_c["scope_exclusions"][0]

    block, used = storage.build_unit_source_context(concept["id"])
    assert [s["label"] for s in used] == ["S1", "S3"]
    assert "[S1·§Wait states]" in block and "PREADY LOW inserts wait states" in block

    topic = storage.get_topic_detail(detail["id"])
    prompt, _ = build_teacher_prompt(
        topic=topic,
        concept=storage.get_concept(concept["id"]),
        recent_messages=[],
        command="explain",
        user_message="開始講解",
        source_context=block,
        source_labels=[s["label"] for s in used],
    )
    assert "本單元來源筆記本" in prompt and "[S1" in prompt
    empty_prompt, _ = build_teacher_prompt(
        topic=topic,
        concept=storage.get_concept(concept["id"]),
        recent_messages=[],
        command="explain",
        user_message="開始講解",
    )
    assert "目前尚無可用來源" in empty_prompt

    assert not hasattr(researcher, "add_user_url") and not hasattr(researcher, "add_user_text")
    # cascade on unit deletion
    storage.delete_concept(concept["id"])
    assert storage.list_unit_sources(concept["id"]) == []


def test_research_config_is_generic_and_capped_at_30():
    import inspect

    from cs_mentor import research, source_fetch

    assert research.MAX_SOURCES_PER_UNIT == 30
    src_code = inspect.getsource(source_fetch)
    assert "documentation-service.arm.com" not in src_code
    assert "raw.githubusercontent.com" not in src_code
    assert "_OFFICIAL_SUFFIXES" not in src_code


def test_explain_15min_backbone_prompt_and_feynman_ai_led_context(tmp_path: Path):
    from cs_mentor.mentor_engine import _is_boilerplate_command_msg

    storage = MentorStorage(tmp_path / "mentor.db")
    detail = import_markdown_outline(
        storage,
        title="Virtual Memory",
        domain="Operating Systems",
        characteristics=["Mechanistic"],
        outline_markdown="## Ch1 Page Tables\n- Multi-level Page Table & TLB",
        description="",
        difficulty="intermediate",
        source_status="user_outline",
    )
    concept = detail["concepts"][0]
    topic = storage.get_topic_detail(detail["id"])

    explain_prompt, _ = build_teacher_prompt(
        topic=topic,
        concept=concept,
        recent_messages=[],
        command="explain",
        user_message="請結合本單元來源與你的專業知識，整理一篇約 15 分鐘閱讀份量、模組化骨幹化且完整涵蓋本單元內容的白話導讀文章（不鑽牛角尖，讀完後我再決定開子單元或進入費曼學習）。",
    )
    assert "15 分鐘" in explain_prompt
    assert "模組化、骨幹化" in explain_prompt
    assert "嚴禁鑽牛角尖" in explain_prompt
    assert "文末絕不要拋出測驗題" in explain_prompt

    # Phase 2 AI-led Feynman Q&A keeps up to 6500 chars of the latest explain article in context
    long_article = ("## 一、核心骨幹\n" + "頁表將虛擬位址翻譯成實體位址。" * 180) + "\n## 四、TLB 尾段重點標記_END_MARKER"
    assert len(long_article) > 2500
    feynman_trigger = "我已經讀完並大致懂了這篇白話講解，請開始第二階段費曼學習：由你依本單元核心骨幹主動向我提問，我來回答。"
    assert _is_boilerplate_command_msg(feynman_trigger)
    feynman_prompt, _ = build_teacher_prompt(
        topic=topic,
        concept=concept,
        recent_messages=[
            {"role": "user", "command": "explain", "content": "請結合本單元來源與你的專業知識，整理一篇約 15 分鐘..."},
            {"role": "mentor", "command": "explain", "content": long_article},
        ],
        command="feynman_check",
        user_message=feynman_trigger,
    )
    assert "TLB 尾段重點標記_END_MARKER" in feynman_prompt
    assert "主動提出第 1 題" in feynman_prompt
    assert "已累計 0 輪學習者實質作答" in feynman_prompt


async def test_unit_blueprint_api_protection_and_prompt_alignment(tmp_path: Path, monkeypatch):
    from cs_mentor.mentor_engine import build_assessor_prompt, needs_unit_blueprint

    monkeypatch.setenv("CS_MENTOR_USERNAME", "shaofu")
    monkeypatch.setenv("CS_MENTOR_PASSWORD", "test-pass-1234")

    t_worker = FakeAcpWorker(tmp_path / "sb_t", "teacher", lambda p, m: "ok")

    def fake_architect(prompt: str, _model: str) -> str:
        assert "自動單元規格師" in prompt
        return (
            '{"summary": "從硬體控制流視角建立 AMBA APB 匯流排的 15 分鐘主幹心智模型。", '
            '"scope_exclusions": ["不展開 AXI 亂序與多拍 burst 傳輸", "不涵蓋 Linux AMBA 驅動程式註冊流程"], '
            '"core_mechanisms": ["PSEL/PENABLE 兩拍狀態機：區分位址建立與資料存取", "PREADY 反壓機制：慢速周邊拉低訊號延長存取拍", "PSLVERR 錯誤回報：單拍回應與總線復原"], '
            '"context_links": ["承接母單元 CoreSight Control Path，解釋暫存器讀寫如何經 APB 傳遞"], '
            '"common_misconceptions": ["誤以為 APB 支援多主控仲裁或管線重疊傳輸"], '
            '"analogy": "像一次只服務一位客人的單線點餐窗口。"}'
        )

    a_worker = FakeAcpWorker(tmp_path / "sb_a", "assessor", fake_architect)
    app = create_app(
        data_dir=tmp_path / "data",
        courses_dir=DEFAULT_COURSES_DIR,
        teacher_worker=t_worker,
        assessor_worker=a_worker,
    )
    storage: MentorStorage = app.state.storage

    # Built-in verified pack units with curated mechanisms should NOT be overwritten automatically
    verified_topic = storage.get_topic_detail("coresight-stage1-hw")
    assert verified_topic is not None
    ch1 = verified_topic["concepts"][0]
    assert needs_unit_blueprint(ch1) is False

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        await client.post(
            "/api/auth/login",
            json={"username": "shaofu", "password": "test-pass-1234"},
        )
        # 1. Spawn a bare subunit -> needs_unit_blueprint must be True
        sp = await client.post(
            f"/api/concepts/{ch1['id']}/subunits",
            json={"title": "AMBA APB 匯流排基礎", "reason": "母單元提到 APB 但沒說明內部握手"},
        )
        assert sp.status_code == 200
        child = sp.json()["concept"]
        assert needs_unit_blueprint(child) is True

        # 2. Manual API trigger fills 4-part blueprint & marks status='auto'
        gen = await client.post(f"/api/concepts/{child['id']}/blueprint/generate", json={"also_research": False})
        assert gen.status_code == 200
        bp_child = gen.json()["concept"]
        assert bp_child["blueprint_status"] == "auto"
        assert len(bp_child["core_mechanisms"]) == 3
        assert len(bp_child["scope_exclusions"]) == 2
        assert len(bp_child["context_links"]) == 1
        assert len(bp_child["common_misconceptions"]) == 1
        assert needs_unit_blueprint(bp_child) is False

        # 3. Verify 4-part blueprint flows into BOTH Teacher explain prompt and Assessor prompt
        topic_fresh = storage.get_topic_detail(verified_topic["id"])
        assert topic_fresh is not None
        t_prompt, _ = build_teacher_prompt(
            topic=topic_fresh,
            concept=bp_child,
            recent_messages=[],
            command="explain",
            user_message="開始講解",
        )
        assert "不展開 AXI 亂序與多拍 burst 傳輸" in t_prompt
        assert "PREADY 反壓機制" in t_prompt
        assert "承接母單元 CoreSight Control Path" in t_prompt
        assert "誤以為 APB 支援多主控仲裁" in t_prompt

        a_prompt = build_assessor_prompt(
            topic=topic_fresh,
            concept=bp_child,
            user_message="PREADY 拉低時會延長 ACCESS 拍",
            teacher_reply="答對了",
            command="feynman_check",
        )
        assert "不展開 AXI 亂序與多拍 burst 傳輸" in a_prompt
        assert "誤以為 APB 支援多主控仲裁" in a_prompt

        # 4. User manual edit via PATCH auto-marks blueprint_status='edited' and protects against auto overwrite
        patched = await client.patch(
            f"/api/concepts/{child['id']}",
            json={
                "core_mechanisms": ["自訂模組 1：只聚焦 PREADY 等待狀態"],
                "scope_exclusions": ["自訂排除：不講 PSLVERR"],
            },
        )
        assert patched.status_code == 200
        edited_child = patched.json()["concept"]
        assert edited_child["blueprint_status"] == "edited"
        assert needs_unit_blueprint(edited_child) is False


def test_coresight_stage1_pack_full_4part_blueprints(tmp_path: Path):
    """Ensure built-in ARM CoreSight Stage 1 YAML pack ships full 4-part blueprints for all 25 units."""
    from cs_mentor.course_loader import load_yaml_course_pack
    from cs_mentor.mentor_engine import needs_unit_blueprint

    storage = MentorStorage(tmp_path / "coresight_bp.db")
    yaml_path = Path(__file__).resolve().parents[1] / "courses" / "coresight_stage1.yaml"
    detail = load_yaml_course_pack(storage, yaml_path, skip_if_exists=False)
    assert detail is not None

    concepts = detail["concepts"]
    l0 = [c for c in concepts if c["depth"] == 0]
    l1 = [c for c in concepts if c["depth"] == 1]
    assert len(l0) == 6
    assert len(l1) == 19
    assert len(concepts) == 25
    assert len(detail["widgets"]) == 4

    for c in concepts:
        assert c["blueprint_status"] == "auto", f"missing blueprint_status on {c['title']}"
        assert len(c["summary"].strip()) >= 30, f"short summary on {c['title']}"
        assert len(c["analogy"].strip()) >= 15, f"missing analogy on {c['title']}"
        assert len(c["core_mechanisms"]) >= 3, f"too few mechanisms on {c['title']}"
        assert len(c["scope_exclusions"]) >= 2, f"missing scope_exclusions on {c['title']}"
        assert len(c["context_links"]) >= 2, f"missing context_links on {c['title']}"
        assert len(c["common_misconceptions"]) >= 2, f"missing common_misconceptions on {c['title']}"
        assert needs_unit_blueprint(c) is False
    storage.close()


# ---------------------------------------------------------------------------
# Shaodian / Obsidian Two-Way Live Sync Tests (Plan A)
# ---------------------------------------------------------------------------

def test_obsidian_sync_path_confinement_and_filename_sanitization(tmp_path: Path):
    """Ensure Shaodian sync strips forbidden chars and blocks all path-traversal attempts."""
    from cs_mentor.obsidian_sync import ObsidianSyncBridge, sanitize_filename_segment

    vault_dir = tmp_path / "vault"
    vault_dir.mkdir()
    storage = MentorStorage(tmp_path / "obs_sec.db")
    bridge = ObsidianSyncBridge(storage, vault_dir=vault_dir)
    assert bridge.enabled is True

    # Forbidden characters & leading dots stripped cleanly
    clean = sanitize_filename_segment('..Ch1: Trace / Control * ? " < > | Path')
    assert not clean.startswith(".")
    for bad in ('\\', '/', ':', '*', '?', '"', '<', '>', '|'):
        assert bad not in clean

    # Path confinement checks
    with pytest.raises(ValueError):
        bridge._resolve_managed_path("../outside.md")
    with pytest.raises(ValueError):
        bridge._resolve_managed_path("CS-Mentor/../Daily/secret.md")
    with pytest.raises(ValueError):
        bridge._resolve_managed_path("Daily/2026-12-19.md")
    with pytest.raises(ValueError):
        bridge._resolve_managed_path("CS-Mentor/.hidden/test.md")
    with pytest.raises(ValueError):
        bridge._resolve_managed_path(".shaodian/config.json")

    ok_path = bridge._resolve_managed_path("CS-Mentor/CoreSight/Ch1.md")
    assert ok_path.is_relative_to(bridge.managed_root)
    storage.close()


def test_obsidian_markdown_roundtrip_preserves_feynman_and_custom_sections(tmp_path: Path):
    """Test two-way Markdown parsing/rendering: Shaodian edits pull cleanly & never get clobbered."""
    import os
    from cs_mentor.obsidian_sync import ObsidianSyncBridge

    vault_dir = tmp_path / "vault"
    vault_dir.mkdir()
    storage = MentorStorage(tmp_path / "obs_rt.db")
    bridge = ObsidianSyncBridge(storage, vault_dir=vault_dir)

    topic = storage.create_topic(
        slug="coresight-demo",
        title="ARM CoreSight: Stage 1",
        domain="Computer Architecture",
        characteristics=["Architectural", "Mechanistic"],
    )
    root = storage.add_concept(
        topic_id=topic["id"],
        title="Ch1 · 三種通道思維",
        summary="建立 Trace / Control / Trigger 三通道心智模型。",
        core_mechanisms=["模組 1：Trace Path", "模組 2：Control Path"],
        scope_exclusions=["不展開 Linux 驅動"],
        context_links=["承接後續 ROM Table"],
        common_misconceptions=["誤以為 APB 與 ATB 共用頻寬"],
    )
    child = storage.spawn_subunit(root["id"], title="ATB 反壓機制", summary="ATVALID/ATREADY")

    # Save initial explain article (with inner ## headings and fenced code containing #) & 1 Feynman note
    explain_v1 = (
        "## 一、全局心智模型\n\n"
        "三條通道各司其職。\n\n"
        "```python\n"
        "## 費曼白話筆記  # 程式碼內的註解絕不可誤判成區段\n"
        "x = 1\n"
        "```\n\n"
        "## 二、核心骨幹\n\n"
        "### 模組 1：Trace Path\n"
        "高速單向資料流 [S1]。"
    )
    storage.set_concept_explain_article(root["id"], explain_v1)
    note1, _ = storage.add_feynman_note(root["id"], "三通道直覺類比", "高速公路＋紅綠燈＋對講機。")

    # Push to Vault
    push_res = bridge.push_concept(root["id"], update_moc=True)
    assert push_res["synced"] is True
    note_file = vault_dir / push_res["note_path"]
    assert note_file.is_file()
    md_text = note_file.read_text(encoding="utf-8")

    # Verify clean Shaodian-native Markdown (zero HTML comments, proper wikilinks, MOC created)
    assert "<!--" not in md_text
    assert "## 白話講解" in md_text
    assert "## 費曼白話筆記" in md_text
    assert "### 三通道直覺類比" in md_text
    assert "[[CS-Mentor/" in md_text
    assert child["title"] in md_text
    moc_file = vault_dir / bridge.topic_moc_rel_path(topic)
    assert moc_file.is_file()
    assert root["title"] in moc_file.read_text(encoding="utf-8")

    # Simulate direct editing inside Shaodian:
    # 1) Annotate explain article, 2) Add a 2nd Feynman note via plain `###` heading,
    # 3) Append an unmanaged custom trailing section `## 個人實驗紀錄`
    edited_md = md_text.replace(
        "高速單向資料流 [S1]。",
        "高速單向資料流 [S1]，==重點：Trace 絕不阻塞 CPU 執行==。",
    ).replace(
        "高速公路＋紅綠燈＋對講機。",
        "高速公路＋紅綠燈＋對講機（在 Shaodian 補充）。\n\n### 為什麼 Control 走 APB？\n因為低速暫存器設定不需要佔用高速匯流排。",
    ) + "\n---\n\n## 個人實驗紀錄\n\n- 2026-12-19 跑完 ATB 反壓實驗台。\n"
    note_file.write_text(edited_md, encoding="utf-8")
    # Bump mtime explicitly to guarantee mtime difference on coarse filesystems
    st = note_file.stat()
    os.utime(note_file, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))

    # Pull back into SQLite
    pull_res = bridge.pull_concept(root["id"])
    assert pull_res["changed"] is True
    assert "explain_article" in pull_res["changed_fields"]
    assert "feynman_notes" in pull_res["changed_fields"]
    fresh = pull_res["concept"]
    assert "==重點：Trace 絕不阻塞 CPU 執行==" in fresh["explain_article"]
    assert len(fresh["feynman_notes"]) == 2
    assert fresh["feynman_notes"][0]["id"] == note1["id"]
    assert "在 Shaodian 補充" in fresh["feynman_notes"][0]["content"]
    assert fresh["feynman_notes"][1]["title"] == "為什麼 Control 走 APB？"
    assert "低速暫存器" in fresh["feynman_notes"][1]["content"]

    # Now simulate regenerating explain article while user also added a 3rd note on disk:
    # `preserve_disk_feynman=True` MUST keep all Feynman notes AND the custom trailing section intact!
    storage.set_concept_explain_article(root["id"], "## 一、全新重寫的白話講解\n\n更精煉的第二版。")
    bridge.push_concept(root["id"], preserve_disk_explain=False, preserve_disk_feynman=True)
    after_regen = note_file.read_text(encoding="utf-8")
    assert "全新重寫的白話講解" in after_regen
    assert "### 三通道直覺類比" in after_regen
    assert "### 為什麼 Control 走 APB？" in after_regen
    assert "## 個人實驗紀錄" in after_regen
    assert "跑完 ATB 反壓實驗台" in after_regen

    # Ensure zero temp files or dot files left behind in managed directory
    for p in bridge.managed_root.rglob("*"):
        assert not p.name.startswith("."), f"unexpected dot entry: {p}"
        assert not p.name.endswith(".tmp"), f"leftover temp file: {p}"

    storage.close()


async def test_api_obsidian_two_way_sync_end_to_end(tmp_path: Path, monkeypatch):
    """End-to-end API test: explain -> auto write Shaodian -> external edit -> pull -> Teacher prompt sees it."""
    import os

    monkeypatch.setenv("CS_MENTOR_USERNAME", "shaofu")
    monkeypatch.setenv("CS_MENTOR_PASSWORD", "test-pass-1234")

    vault_dir = tmp_path / "vault"
    vault_dir.mkdir()

    def teacher_reply(prompt: str, _model: str) -> str:
        if "command=explain" in prompt:
            return "## 一、白話導讀\n\nATB 反壓是由下游拉低 ATREADY 通知上游暫停送資料。"
        return "收到！我們根據你剛改好的講義開始第一題費曼提問。"

    def assessor_reply(_prompt: str, _model: str) -> str:
        return '{"should_update": false, "summary": "ok"}'

    t_worker = FakeAcpWorker(tmp_path / "sb_t", "teacher", teacher_reply)
    a_worker = FakeAcpWorker(tmp_path / "sb_a", "assessor", assessor_reply)
    app = create_app(
        data_dir=tmp_path / "data",
        courses_dir=tmp_path / "empty_courses",
        teacher_worker=t_worker,
        assessor_worker=a_worker,
        obsidian_vault_dir=vault_dir,
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        login = await client.post(
            "/api/auth/login",
            json={"username": "shaofu", "password": "test-pass-1234"},
        )
        assert login.status_code == 200

        meta = (await client.get("/api/meta")).json()
        assert meta["obsidian"]["enabled"] is True

        created = await client.post(
            "/api/topics",
            json={
                "title": "CoreSight Sync Demo",
                "domain": "Computer Architecture",
                "characteristics": ["Architectural"],
                "outline_markdown": "# Ch1\n- ATB 反壓握手\n",
                "use_ai_roadmap": False,
            },
        )
        assert created.status_code == 200
        topic = created.json()["topic"]
        cid = topic["concepts"][0]["id"]

        # 1. Run `explain` via /api/chat/stream -> fixes explain_article & writes Shaodian .md
        resp = await client.post(
            "/api/chat/stream",
            json={
                "topic_id": topic["id"],
                "concept_id": cid,
                "command": "explain",
                "message": "請整理白話講解",
            },
        )
        assert resp.status_code == 200
        assert '"explain_saved": true' in resp.text
        assert '"obsidian_synced": true' in resp.text

        # 2. Check /api/concepts/{cid}/obsidian links & actual file in Vault
        obs = (await client.get(f"/api/concepts/{cid}/obsidian")).json()
        assert obs["synced"] is True
        assert obs["links"]["file_exists"] is True
        assert "note=CS-Mentor/" in obs["links"]["note_url"]
        assert "heading=" in obs["links"]["feynman_url"]
        note_file = vault_dir / obs["links"]["note_path"]
        assert note_file.is_file()
        assert "ATB 反壓是由下游拉低 ATREADY" in note_file.read_text(encoding="utf-8")

        # 3. Create Feynman note via API -> written into same Shaodian .md without losing explain
        n_res = await client.post(
            f"/api/concepts/{cid}/notes",
            json={"title": "反壓直覺", "content": "就像收銀台塞車舉手喊停。"},
        )
        assert n_res.status_code == 200
        disk_md = note_file.read_text(encoding="utf-8")
        assert "### 反壓直覺" in disk_md
        assert "ATB 反壓是由下游拉低 ATREADY" in disk_md

        # 4. Simulate learner editing directly in Shaodian Vault
        edited_disk = disk_md.replace(
            "通知上游暫停送資料。",
            "通知上游暫停送資料（Shaodian 自訂標記：FIFO 水位警戒）。",
        ).replace(
            "就像收銀台塞車舉手喊停。",
            "就像收銀台塞車舉手喊停。\n\n### 在 Shaodian 新寫的第二則筆記\nATVALID 必須在 ATREADY 拉高前維持穩定。",
        )
        note_file.write_text(edited_disk, encoding="utf-8")
        st = note_file.stat()
        os.utime(note_file, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))

        # 5. GET /api/topics/{tid} automatically detects mtime change & pulls fresh content
        t_fresh = (await client.get(f"/api/topics/{topic['id']}")).json()["topic"]
        c_fresh = next(c for c in t_fresh["concepts"] if c["id"] == cid)
        assert "FIFO 水位警戒" in c_fresh["explain_article"]
        assert len(c_fresh["feynman_notes"]) == 2
        assert c_fresh["feynman_notes"][1]["title"] == "在 Shaodian 新寫的第二則筆記"

        # 6. Clear chat messages -> fixed explain_article stays intact and Teacher still sees it in Feynman mode!
        clr = await client.delete(f"/api/topics/{topic['id']}/messages?concept_id={cid}")
        assert clr.status_code == 200

        t_worker.calls.clear()
        feynman_resp = await client.post(
            "/api/chat/stream",
            json={
                "topic_id": topic["id"],
                "concept_id": cid,
                "command": "feynman_check",
                "message": "我已經讀完並大致懂了這篇白話講解，請開始第二階段費曼學習",
            },
        )
        assert feynman_resp.status_code == 200
        assert len(t_worker.calls) == 1
        sent_prompt = t_worker.calls[0]["prompt"]
        assert "FIFO 水位警戒" in sent_prompt
        assert "在 Shaodian 新寫的第二則筆記" in sent_prompt

        # 7. Topic-level bulk sync creates/refreshes MOC and all unit files cleanly
        bulk = await client.post(f"/api/topics/{topic['id']}/obsidian/sync")
        assert bulk.status_code == 200
        bulk_data = bulk.json()
        assert bulk_data["synced"] is True
        assert bulk_data["total"] == len(topic["concepts"])
        assert (vault_dir / bulk_data["links"]["moc_path"]).is_file()


async def test_obsidian_nested_folder_hierarchy_relocation_and_legacy_migration(
    tmp_path: Path, monkeypatch
):
    import os

    monkeypatch.setenv("CS_MENTOR_USERNAME", "shaofu")
    monkeypatch.setenv("CS_MENTOR_PASSWORD", "test-pass-1234")

    vault_dir = tmp_path / "shaodian_vault"
    vault_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setenv("CS_MENTOR_OBSIDIAN_VAULT_DIR", str(vault_dir))

    t_worker = FakeAcpWorker(tmp_path / "sb_t", "teacher", lambda p, m: "ok")
    a_worker = FakeAcpWorker(tmp_path / "sb_a", "assessor", lambda p, m: "{}")
    app = create_app(
        data_dir=tmp_path / "data",
        courses_dir=tmp_path / "empty_courses",
        teacher_worker=t_worker,
        assessor_worker=a_worker,
        obsidian_vault_dir=vault_dir,
    )
    storage: MentorStorage = app.state.storage
    obsidian = app.state.obsidian

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        assert (
            await client.post(
                "/api/auth/login",
                json={"username": "shaofu", "password": "test-pass-1234"},
            )
        ).status_code == 200

        created = await client.post(
            "/api/topics",
            json={
                "title": "Nested Tree Topic",
                "domain": "Computer Architecture",
                "characteristics": ["Architectural"],
                "outline_markdown": "## Ch1 架構\n- ROM Table\n- LAR 鎖\n## Ch2 匯流排\n- ATB 握手\n",
                "use_ai_roadmap": False,
            },
        )
        assert created.status_code == 200
        topic = created.json()["topic"]
        tid = topic["id"]
        concepts = storage.list_concepts(tid)
        ch1 = next(c for c in concepts if "Ch1" in c["title"])
        rom = next(c for c in concepts if c["title"] == "ROM Table")
        lar = next(c for c in concepts if c["title"] == "LAR 鎖")
        ch2 = next(c for c in concepts if "Ch2" in c["title"])

        # 1. Verify initial nested folder structure (branch -> folder/00-title.md, leaf -> NN-title.md)
        ch1_path = ch1["obsidian_note_path"]
        rom_path = rom["obsidian_note_path"]
        lar_path = lar["obsidian_note_path"]
        assert ch1_path.endswith("/01-Ch1 架構/00-Ch1 架構.md")
        assert rom_path.endswith("/01-Ch1 架構/01-ROM Table.md")
        assert lar_path.endswith("/01-Ch1 架構/02-LAR 鎖.md")
        assert (vault_dir / ch1_path).is_file()
        assert (vault_dir / rom_path).is_file()
        assert "aliases:" in (vault_dir / rom_path).read_text(encoding="utf-8")

        # 2. Edit leaf ROM Table directly in Shaodian (add Feynman note + custom extra section)
        rom_file = vault_dir / rom_path
        rom_md = rom_file.read_text(encoding="utf-8")
        rom_edited = rom_md.replace(
            "> 尚無費曼白話筆記。可在此新增 `### 筆記標題` 並用自己的話寫下因果理解，將自動同步回 CS Mentor。",
            "### 探索起點\n由 APB-AP 的 BASE 暫存器開始走訪。",
        ) + "\n---\n\n## 我的個人補充\n保留這一段在資料夾升級搬家後絕不能消失。\n"
        rom_file.write_text(rom_edited, encoding="utf-8")
        st = rom_file.stat()
        os.utime(rom_file, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000))

        # 3. Spawn L2 subunit under ROM Table -> ROM Table upgrades from leaf file to nested folder!
        sp = await client.post(
            f"/api/concepts/{rom['id']}/subunits",
            json={"title": "CIDR 與 PIDR", "reason": "細究身分證暫存器"},
        )
        assert sp.status_code == 200
        l2 = sp.json()["concept"]
        rom_after = storage.get_concept(rom["id"])
        assert rom_after is not None
        new_rom_path = rom_after["obsidian_note_path"]
        new_l2_path = l2["obsidian_note_path"]
        assert new_rom_path.endswith("/01-Ch1 架構/01-ROM Table/00-ROM Table.md")
        assert new_l2_path.endswith("/01-Ch1 架構/01-ROM Table/01-CIDR 與 PIDR.md")
        # Old leaf file removed, new nested files exist
        assert not rom_file.exists()
        assert (vault_dir / new_rom_path).is_file()
        assert (vault_dir / new_l2_path).is_file()
        # Both Shaodian-authored Feynman note and custom trailing section survived relocation!
        relocated_text = (vault_dir / new_rom_path).read_text(encoding="utf-8")
        assert "### 探索起點" in relocated_text
        assert "由 APB-AP 的 BASE 暫存器開始走訪。" in relocated_text
        assert "## 我的個人補充" in relocated_text
        assert "保留這一段在資料夾升級搬家後絕不能消失。" in relocated_text
        # Parent & MOC wikilinks updated to new nested path
        ch1_text = (vault_dir / ch1_path).read_text(encoding="utf-8")
        assert "01-Ch1 架構/01-ROM Table/00-ROM Table|" in ch1_text

        # 4. Move L2 subunit to Ch2 -> ROM Table downgrades back to leaf file & empty folder is pruned!
        mv = await client.post(
            f"/api/concepts/{l2['id']}/move",
            json={"parent_concept_id": ch2["id"]},
        )
        assert mv.status_code == 200
        rom_leaf_again = storage.get_concept(rom["id"])
        l2_moved = storage.get_concept(l2["id"])
        assert rom_leaf_again is not None and l2_moved is not None
        assert rom_leaf_again["obsidian_note_path"].endswith("/01-Ch1 架構/01-ROM Table.md")
        assert l2_moved["obsidian_note_path"].endswith("/02-Ch2 匯流排/02-CIDR 與 PIDR.md")
        assert (vault_dir / rom_leaf_again["obsidian_note_path"]).is_file()
        assert not (vault_dir / new_rom_path).exists()
        # Empty folder pruned cleanly
        old_rom_dir = (vault_dir / new_rom_path).parent
        assert not old_rom_dir.exists()
        # Custom content still preserved after second relocation!
        assert "## 我的個人補充" in (vault_dir / rom_leaf_again["obsidian_note_path"]).read_text(
            encoding="utf-8"
        )

        # 5. Simulate legacy flat-file migration -> sync_topic relocates and deletes old flat files
        topic_folder = obsidian.ensure_topic_folder(storage.get_topic(tid))
        legacy_flat_rel = f"CS-Mentor/{topic_folder}/LAR 鎖.md"
        legacy_flat_file = vault_dir / legacy_flat_rel
        legacy_flat_file.write_text(
            (vault_dir / lar["obsidian_note_path"]).read_text(encoding="utf-8").replace(
                "尚無費曼白話筆記。可在此新增 `### 筆記標題` 並用自己的話寫下因果理解，將自動同步回 CS Mentor。",
                "### 舊扁平檔遷移測試\n0xC5ACCE55 是防手殘鑰匙。",
            ),
            encoding="utf-8",
        )
        # Remove the nested copy and point DB record to legacy flat path
        (vault_dir / lar["obsidian_note_path"]).unlink()
        storage.set_concept_obsidian_meta(lar["id"], note_path=legacy_flat_rel, mtime_ns=1)

        res = obsidian.sync_topic(tid, pull_first=True)
        assert res["synced"] is True
        assert res["relocated"] >= 1
        assert not legacy_flat_file.exists()
        lar_migrated = storage.get_concept(lar["id"])
        assert lar_migrated is not None
        assert lar_migrated["obsidian_note_path"].endswith("/01-Ch1 架構/02-LAR 鎖.md")
        assert "0xC5ACCE55 是防手殘鑰匙。" in (
            vault_dir / lar_migrated["obsidian_note_path"]
        ).read_text(encoding="utf-8")


async def test_api_chat_status_and_global_done_event_for_mobile_recovery(
    tmp_path: Path, monkeypatch
):
    """Verify /api/chat/status and global chat_turn_done broadcast allow mobile PWA stream recovery."""
    monkeypatch.setenv("CS_MENTOR_USERNAME", "shaofu")
    monkeypatch.setenv("CS_MENTOR_PASSWORD", "test-pass-1234")

    vault_dir = tmp_path / "vault"
    vault_dir.mkdir()

    def teacher_reply(prompt: str, _model: str) -> str:
        if "command=explain" in prompt:
            return "## 一、白話導讀\n\n手機斷線後，後端仍會完整生成並寫入資料庫與 Shaodian。"
        return "費曼提問 1：請用白話解釋。"

    def assessor_reply(_prompt: str, _model: str) -> str:
        return '{"should_update": false, "summary": "ok"}'

    t_worker = FakeAcpWorker(tmp_path / "sb_t", "teacher", teacher_reply)
    a_worker = FakeAcpWorker(tmp_path / "sb_a", "assessor", assessor_reply)
    app = create_app(
        data_dir=tmp_path / "data",
        courses_dir=tmp_path / "empty_courses",
        teacher_worker=t_worker,
        assessor_worker=a_worker,
        obsidian_vault_dir=vault_dir,
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        login = await client.post(
            "/api/auth/login",
            json={"username": "shaofu", "password": "test-pass-1234"},
        )
        assert login.status_code == 200

        created = await client.post(
            "/api/topics",
            json={
                "title": "Mobile Recovery Test",
                "domain": "Computer Architecture",
                "characteristics": ["Architectural"],
                "outline_markdown": "# Ch1 · 三種通道\n",
                "use_ai_roadmap": False,
            },
        )
        assert created.status_code == 200
        topic = created.json()["topic"]
        cid = topic["concepts"][0]["id"]

        # 1. Idle before generation
        st0 = (
            await client.get(f"/api/chat/status?topic_id={topic['id']}&concept_id={cid}")
        ).json()
        assert st0["status"] == "idle"
        assert st0["has_explain_article"] is False

        # 2. Subscribe to global EventBus, run explain stream, confirm chat_turn_done event fires
        sub_q = app.state.events.subscribe()
        try:
            resp = await client.post(
                "/api/chat/stream",
                json={
                    "topic_id": topic["id"],
                    "concept_id": cid,
                    "command": "explain",
                    "message": "請整理白話講解",
                },
            )
            assert resp.status_code == 200
            assert '"explain_saved": true' in resp.text

            ev = await asyncio.wait_for(sub_q.get(), timeout=2.0)
            assert ev["type"] == "chat_turn_done"
            assert ev["topic_id"] == topic["id"]
            assert ev["concept_id"] == cid
            assert ev["explain_saved"] is True
            assert ev["mentor_message_id"]
        finally:
            app.state.events.unsubscribe(sub_q)

        # 3. /api/chat/status reports done + saved article metadata for reconnecting PWA clients
        st1 = (
            await client.get(f"/api/chat/status?topic_id={topic['id']}&concept_id={cid}")
        ).json()
        assert st1["status"] == "done"
        assert st1["explain_saved"] is True
        assert st1["has_explain_article"] is True
        assert st1["explain_updated_at"] is not None
        assert st1["mentor_message_id"] is not None





