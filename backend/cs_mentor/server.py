"""FastAPI application for CS Learning Mentor OS."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncGenerator

from fastapi import Depends, FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .acp_client import AcpError, SandboxedAcpWorker, list_agy_models
from .auth import SESSION_COOKIE, SESSION_TTL_SECONDS, AuthManager
from .course_loader import ensure_builtin_courses, import_markdown_outline
from .mentor_engine import MentorEngine
from .models import (
    ALL_DIMENSIONS,
    CS_DOMAINS,
    DIMENSION_LABELS,
    TEACHING_STRATEGIES,
    TOPIC_CHARACTERISTICS,
    ChangePasswordRequest,
    ChatTurnRequest,
    ConceptCreateRequest,
    ConceptUpdateRequest,
    ExplainArticleUpdateRequest,
    FeynmanNoteCreateRequest,
    FeynmanNoteUpdateRequest,
    GenerateBlueprintRequest,
    LoginRequest,
    ManualDimensionOverrideRequest,
    MisconceptionCreateRequest,
    MisconceptionUpdateRequest,
    MoveConceptRequest,
    ObsidianSyncRequest,
    PrerequisiteUpdateRequest,
    RestoreLayoutRequest,
    ReviewRecordRequest,
    SettingsUpdateRequest,
    SpawnSubunitRequest,
    TopicCreateRequest,
    UnresolvedQuestionRequest,
    UnresolvedQuestionUpdateRequest,
    WidgetPinRequest,
    WidgetTogglePinRequest,
)
from .obsidian_sync import ObsidianSyncBridge
from .research import UnitResearcher
from .source_fetch import TIER_LABELS
from .storage import MentorStorage
from .whisper_stt import transcribe_audio_bytes, whisper_available

logger = logging.getLogger("cs_mentor.server")

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = PROJECT_ROOT / "data"
DEFAULT_COURSES_DIR = PROJECT_ROOT / "courses"
STATIC_DIR = Path(__file__).resolve().parent / "static"


class EventHub:
    """Lightweight fan-out queue pushing background Assessor SQLite receipts over SSE."""

    def __init__(self) -> None:
        self._subscribers: set[asyncio.Queue[dict[str, Any]]] = set()

    def subscribe(self) -> asyncio.Queue[dict[str, Any]]:
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=64)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue[dict[str, Any]]) -> None:
        self._subscribers.discard(q)

    async def publish(self, event: dict[str, Any]) -> None:
        for q in list(self._subscribers):
            try:
                q.put_nowait(event)
            except asyncio.QueueFull:
                try:
                    q.get_nowait()
                    q.put_nowait(event)
                except Exception:
                    pass


def _client_ip(request: Request) -> str:
    xff = request.headers.get("x-forwarded-for", "").strip()
    if xff:
        return xff.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


def _is_https(request: Request) -> bool:
    if request.url.scheme == "https":
        return True
    return request.headers.get("x-forwarded-proto", "").lower() == "https"


def _sse_pack(event: str, payload: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


def create_app(
    *,
    data_dir: Path | None = None,
    courses_dir: Path | None = None,
    teacher_worker: SandboxedAcpWorker | None = None,
    assessor_worker: SandboxedAcpWorker | None = None,
    research_workers: list[SandboxedAcpWorker] | None = None,
    obsidian_vault_dir: Path | None = None,
) -> FastAPI:
    data_root = Path(data_dir or DEFAULT_DATA_DIR)
    data_root.mkdir(parents=True, exist_ok=True)
    courses_root = Path(courses_dir or DEFAULT_COURSES_DIR)

    storage = MentorStorage(data_root / "mentor.db")
    auth = AuthManager(data_root)
    events = EventHub()

    # Keep unit tests strictly isolated from the live Shaodian Vault unless explicitly provided
    if obsidian_vault_dir is not None:
        eff_vault_dir: Path | None = Path(obsidian_vault_dir)
    elif teacher_worker is not None:
        eff_vault_dir = data_root / "obsidian_vault_isolated"
        eff_vault_dir.mkdir(parents=True, exist_ok=True)
    else:
        eff_vault_dir = None

    obsidian = ObsidianSyncBridge(storage=storage, vault_dir=eff_vault_dir)

    t_worker = teacher_worker or SandboxedAcpWorker(
        sandbox_dir=data_root / "acp_empty_sandbox_teacher",
        label="teacher",
    )
    a_worker = assessor_worker or SandboxedAcpWorker(
        sandbox_dir=data_root / "acp_empty_sandbox_assessor",
        label="assessor",
    )

    async def _on_audit_ready(audit: dict[str, Any]) -> None:
        cid = audit.get("concept_id")
        if cid and audit.get("status") == "applied":
            obsidian.safe_push_concept(
                str(cid),
                preserve_disk_explain=True,
                preserve_disk_feynman=True,
                update_moc=True,
            )
        await events.publish({"type": "assessment_audit", "audit": audit})

    engine = MentorEngine(
        storage=storage,
        teacher_worker=t_worker,
        assessor_worker=a_worker,
        on_audit_ready=_on_audit_ready,
    )

    # NotebookLM-style per-unit source researcher. Uses the SAME hardened sandboxed
    # ACP worker class (empty cwd, deny-all permissions); only the built-in read-only
    # search_web tool is available to it. Page fetching happens in backend code.
    import os as _os

    research_enabled = research_workers is not None or (
        teacher_worker is None and _os.environ.get("CS_MENTOR_DISABLE_RESEARCH") != "1"
    )
    r_workers = research_workers if research_workers is not None else (
        [
            SandboxedAcpWorker(
                sandbox_dir=data_root / f"acp_empty_sandbox_research_{i}",
                label=f"research{i}",
            )
            for i in range(2)
        ]
        if research_enabled
        else []
    )

    async def _on_research_event(ev: dict[str, Any]) -> None:
        if ev.get("status") == "done" and ev.get("concept_id"):
            cid = str(ev["concept_id"])
            c = storage.get_concept(cid)
            if c and c.get("obsidian_note_path"):
                obsidian.safe_push_concept(
                    cid,
                    preserve_disk_explain=True,
                    preserve_disk_feynman=True,
                    update_moc=False,
                )
        await events.publish(ev)

    researcher = UnitResearcher(storage=storage, workers=r_workers, on_event=_on_research_event)

    async def _auto_research(concept_ids: list[str]) -> None:
        if not research_enabled:
            return
        for cid in concept_ids:
            try:
                await researcher.enqueue(cid)
            except Exception:
                logger.exception("auto research enqueue failed for %s", cid)

    # Seed verified built-in courses (e.g. ARM CoreSight Stage 1) through unified loader
    ensure_builtin_courses(storage, courses_root)

    models_cache: dict[str, Any] = {"items": [], "fetched_at": 0.0}
    bg_tasks: set[asyncio.Task[Any]] = set()
    chat_jobs: dict[str, dict[str, Any]] = {}

    def _chat_job_key(topic_id: str, concept_id: str | None) -> str:
        return f"{topic_id}::{concept_id or '__root__'}"

    def _prune_chat_jobs() -> None:
        now = time.time()
        stale = [
            k
            for k, v in chat_jobs.items()
            if (v.get("status") != "running" and now - float(v.get("updated_at") or 0) > 600)
            or (v.get("status") == "running" and now - float(v.get("updated_at") or 0) > 900)
        ]
        for k in stale:
            chat_jobs.pop(k, None)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        if research_enabled:
            researcher.start()
        yield
        await researcher.stop()
        for t in list(bg_tasks):
            t.cancel()
        await t_worker.close()
        await a_worker.close()
        storage.close()

    app = FastAPI(title="CS Learning Mentor OS", version="0.1.0", lifespan=lifespan)
    app.state.storage = storage
    app.state.auth = auth
    app.state.engine = engine
    app.state.researcher = researcher
    app.state.obsidian = obsidian
    app.state.events = events
    app.state.teacher_worker = t_worker
    app.state.assessor_worker = a_worker

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next):
        resp: Response = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        return resp

    def require_auth(request: Request) -> str:
        sid = request.cookies.get(SESSION_COOKIE)
        if not auth.validate_session(sid):
            raise HTTPException(status_code=401, detail="請先登入")
        return auth.username

    # ---------------- Health & Auth ----------------
    @app.api_route("/api/health", methods=["GET", "HEAD"])
    async def health() -> dict[str, Any]:
        return {
            "ok": True,
            "service": "cs-learning-mentor",
            "whisper_available": whisper_available(),
            "acp_sandbox_enforced": True,
            "denied_permission_count": (
                t_worker.denied_permission_count + a_worker.denied_permission_count
            ),
        }

    @app.get("/api/auth/me")
    async def auth_me(request: Request) -> dict[str, Any]:
        sid = request.cookies.get(SESSION_COOKIE)
        ok = auth.validate_session(sid)
        return {"authenticated": ok, "username": auth.username if ok else None}

    @app.post("/api/auth/login")
    async def auth_login(body: LoginRequest, request: Request, response: Response) -> dict[str, Any]:
        ip = _client_ip(request)
        if auth.is_rate_limited(ip):
            raise HTTPException(
                status_code=429, detail="登入失敗次數過多，請稍後再試（10 分鐘後重試）"
            )
        if not auth.verify_credentials(body.username, body.password):
            auth.record_failure(ip)
            raise HTTPException(status_code=401, detail="帳號或密碼錯誤")
        sid = auth.create_session(request.headers.get("user-agent", ""))
        response.set_cookie(
            key=SESSION_COOKIE,
            value=sid,
            max_age=SESSION_TTL_SECONDS,
            httponly=True,
            samesite="lax",
            secure=_is_https(request),
            path="/",
        )
        return {"ok": True, "username": auth.username}

    @app.post("/api/auth/logout")
    async def auth_logout(request: Request, response: Response) -> dict[str, Any]:
        auth.revoke_session(request.cookies.get(SESSION_COOKIE))
        response.delete_cookie(SESSION_COOKIE, path="/")
        return {"ok": True}

    @app.post("/api/auth/change-password")
    async def auth_change_pw(
        body: ChangePasswordRequest,
        request: Request,
        response: Response,
        _user: str = Depends(require_auth),
    ) -> dict[str, Any]:
        if not auth.change_password(body.current_password, body.new_password, body.new_username):
            raise HTTPException(status_code=400, detail="目前密碼不正確")
        sid = auth.create_session(request.headers.get("user-agent", ""))
        response.set_cookie(
            key=SESSION_COOKIE,
            value=sid,
            max_age=SESSION_TTL_SECONDS,
            httponly=True,
            samesite="lax",
            secure=_is_https(request),
            path="/",
        )
        return {"ok": True, "username": auth.username}

    # ---------------- Meta, Settings & Models ----------------
    @app.get("/api/meta")
    async def get_meta(_user: str = Depends(require_auth)) -> dict[str, Any]:
        return {
            "domains": CS_DOMAINS,
            "characteristics": TOPIC_CHARACTERISTICS,
            "strategies": TEACHING_STRATEGIES,
            "dimensions": [
                {"key": d, **DIMENSION_LABELS[d]} for d in ALL_DIMENSIONS
            ],
            "whisper_available": whisper_available(),
            "settings": storage.get_settings(),
            "security": {
                "acp_sandbox": True,
                "permission_policy": "deny_all",
                "denied_permission_count": (
                    t_worker.denied_permission_count + a_worker.denied_permission_count
                ),
                "teacher_alive": t_worker.alive,
                "assessor_alive": a_worker.alive,
            },
            "obsidian": {
                "enabled": obsidian.enabled,
                "base_url": obsidian.shaodian_base_url,
                "graph_url": obsidian.build_graph_url(),
            },
        }

    @app.get("/api/models")
    async def get_models(
        refresh: bool = False, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        now = time.time()
        if not refresh and models_cache["items"] and (now - models_cache["fetched_at"] < 300):
            return {"models": models_cache["items"], "cached": True}
        try:
            items = await list_agy_models(timeout=20.0)
            models_cache["items"] = items
            models_cache["fetched_at"] = now
            return {"models": items, "cached": False}
        except Exception as exc:
            fallback = [
                {"id": "gemini-4-neon-high", "name": "Gemini 4 Neon (High)"},
                {"id": "gemini-4-hydrogen-medium", "name": "Gemini 4 Hydrogen (Medium)"},
                {"id": "claude-opus-5-5-high", "name": "Claude Opus 5.5 (High)"},
                {"id": "claude-sonnet-5-5-high", "name": "Claude Sonnet 5.5 (High)"},
            ]
            return {"models": models_cache["items"] or fallback, "error": str(exc)}

    @app.get("/api/settings")
    async def get_settings(_user: str = Depends(require_auth)) -> dict[str, Any]:
        return {"settings": storage.get_settings()}

    @app.patch("/api/settings")
    async def patch_settings(
        body: SettingsUpdateRequest, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        updates = {k: v for k, v in body.model_dump().items() if v is not None}
        return {"settings": storage.update_settings(updates)}

    # ---------------- Real-time Event Stream (Assessor receipts) ----------------
    @app.get("/api/events")
    async def sse_events(request: Request, _user: str = Depends(require_auth)):
        q = events.subscribe()

        async def gen() -> AsyncGenerator[str, None]:
            try:
                yield _sse_pack("connected", {"ok": True})
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        ev = await asyncio.wait_for(q.get(), timeout=15.0)
                        yield _sse_pack(ev.get("type", "event"), ev)
                    except asyncio.TimeoutError:
                        yield ": keepalive\n\n"
            finally:
                events.unsubscribe(q)

        return StreamingResponse(
            gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # ---------------- SRS Due Reviews (Concept-level across all topics) ----------------
    @app.get("/api/reviews/due")
    async def due_reviews(
        include_upcoming: bool = False, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        items = storage.list_due_reviews(include_upcoming=include_upcoming)
        due_only = [x for x in items if x["is_due"]]
        return {"due_count": len(due_only), "items": items}

    # ---------------- Topics & Unified Outline Import ----------------
    @app.get("/api/topics")
    async def list_topics(_user: str = Depends(require_auth)) -> dict[str, Any]:
        return {"topics": storage.list_topics()}

    @app.post("/api/topics")
    async def create_topic(
        body: TopicCreateRequest, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        has_outline = bool(body.outline_markdown.strip())
        detail = import_markdown_outline(
            storage,
            title=body.title,
            domain=body.domain,
            characteristics=body.characteristics,
            outline_markdown=body.outline_markdown,
            description=body.description,
            difficulty=body.difficulty,
            source_status="user_outline" if has_outline else "ai_draft_unverified",
        )
        ai_generated = False
        ai_warning = ""
        if not has_outline and body.use_ai_roadmap:
            try:
                detail = await engine.generate_ai_draft_roadmap(detail["id"])
                ai_generated = True
            except Exception as exc:
                ai_warning = f"已先建立主題草稿，AI 自動展開路線暫時失敗（可稍後按「建立學習路線」）：{exc}"
        if obsidian.enabled and (detail.get("concepts") or []):
            try:
                obsidian.sync_topic(detail["id"], pull_first=False)
            except Exception:
                pass
        await _auto_research([c["id"] for c in (detail.get("concepts") or [])])
        return {"topic": detail, "ai_generated": ai_generated, "warning": ai_warning}

    @app.get("/api/topics/{topic_id}")
    async def get_topic(topic_id: str, _user: str = Depends(require_auth)) -> dict[str, Any]:
        detail = storage.get_topic_detail(topic_id)
        if not detail:
            raise HTTPException(status_code=404, detail="找不到該主題")
        # Lightweight mtime-only check to pull any direct Shaodian edits instantaneously
        if obsidian.enabled:
            pulled_any = False
            for c in detail.get("concepts") or []:
                if c.get("obsidian_note_path"):
                    res = obsidian.safe_pull_concept(c["id"])
                    if res and res.get("changed"):
                        pulled_any = True
            if pulled_any:
                detail = storage.get_topic_detail(detail["id"]) or detail
        detail["obsidian"] = obsidian.get_topic_links(detail)
        return {"topic": detail}

    @app.patch("/api/topics/{topic_id}")
    async def patch_topic(
        topic_id: str, body: dict[str, Any], _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        updated = storage.update_topic(topic_id, body)
        if not updated:
            raise HTTPException(status_code=404, detail="找不到該主題")
        return {"topic": storage.get_topic_detail(updated["id"])}

    @app.delete("/api/topics/{topic_id}")
    async def delete_topic(topic_id: str, _user: str = Depends(require_auth)) -> dict[str, Any]:
        if not storage.delete_topic(topic_id):
            raise HTTPException(status_code=404, detail="找不到該主題")
        return {"ok": True}

    @app.post("/api/topics/{topic_id}/generate-roadmap")
    async def regen_roadmap(topic_id: str, _user: str = Depends(require_auth)) -> dict[str, Any]:
        try:
            detail = await engine.generate_ai_draft_roadmap(topic_id)
            await _auto_research([c["id"] for c in (detail.get("concepts") or [])])
            return {"topic": detail}
        except KeyError:
            raise HTTPException(status_code=404, detail="找不到該主題")
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"無法生成路線草稿：{exc}")

    @app.get("/api/topics/{topic_id}/export")
    async def export_markdown(topic_id: str, _user: str = Depends(require_auth)):
        try:
            md = storage.export_topic_markdown(topic_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="找不到該主題")
        topic = storage.get_topic(topic_id)
        fname = f"{topic['slug'] if topic else topic_id}_learning_record.md"
        return PlainTextResponse(
            md,
            media_type="text/markdown; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{fname}"'},
        )

    # ---------------- Concepts, Prerequisites, Scores, Misconceptions, Questions ----------------
    @app.post("/api/topics/{topic_id}/concepts")
    async def add_concept(
        topic_id: str, body: ConceptCreateRequest, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        if not storage.get_topic(topic_id):
            raise HTTPException(status_code=404, detail="找不到該主題")
        depth = 0
        parent: dict[str, Any] | None = None
        if body.parent_concept_id:
            parent = storage.get_concept(body.parent_concept_id)
            if not parent or parent["topic_id"] != topic_id:
                raise HTTPException(status_code=404, detail="找不到指定的母單元")
            depth = int(parent.get("depth") or 0) + 1
        c = storage.add_concept(
            topic_id=topic_id,
            parent_concept_id=body.parent_concept_id,
            depth=depth,
            chapter_num=int(parent["chapter_num"]) if parent else body.chapter_num,
            chapter_title=str(parent["chapter_title"]) if parent else body.chapter_title,
            order_idx=None,
            title=body.title,
            summary=body.summary,
            core_mechanisms=body.core_mechanisms,
            scope_exclusions=body.scope_exclusions,
            context_links=body.context_links,
            common_misconceptions=body.common_misconceptions,
            learning_objectives=body.learning_objectives,
            depends_on=body.depends_on,
            blueprint_status="edited" if body.core_mechanisms else "",
            source_status="user_outline",
        )
        ensure_ids = [c["id"]]
        if parent:
            deps = list(parent.get("depends_on") or [])
            if c["id"] not in deps:
                deps.append(c["id"])
                storage.update_concept(parent["id"], {"depends_on": deps})
            ensure_ids.append(parent["id"])
        obsidian.safe_refresh_topic_links(topic_id, ensure_ids=ensure_ids)
        await _auto_research([c["id"]])
        return {"concept": storage.get_concept(c["id"]) or c}

    @app.post("/api/concepts/{concept_id}/subunits")
    async def spawn_subunit(
        concept_id: str, body: SpawnSubunitRequest, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        try:
            child = storage.spawn_subunit(
                concept_id,
                title=body.title,
                summary=body.summary,
                reason=body.reason,
                source_status="ai_draft_unverified",
            )
            obsidian.safe_refresh_topic_links(
                str(child["topic_id"]),
                ensure_ids=[child["id"], concept_id],
            )
            await _auto_research([child["id"]])
            return {"concept": storage.get_concept(child["id"]) or child}
        except KeyError:
            raise HTTPException(status_code=404, detail="找不到母單元")

    @app.post("/api/concepts/{concept_id}/move")
    async def move_concept(
        concept_id: str, body: MoveConceptRequest, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        try:
            moved = storage.move_concept(
                concept_id,
                parent_concept_id=body.parent_concept_id,
                position=body.position,
                anchor_concept_id=body.anchor_concept_id,
            )
            obsidian.safe_refresh_topic_links(moved["topic_id"])
            return {
                "concept": moved,
                "concepts": storage.list_concepts(moved["topic_id"]),
            }
        except KeyError:
            raise HTTPException(status_code=404, detail="找不到指定的學習單元")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/api/concepts/{concept_id}/reorganize-subunits")
    async def reorganize_concept_subunits(
        concept_id: str, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        target = storage.get_concept(concept_id)
        if not target:
            raise HTTPException(status_code=404, detail="找不到指定的學習單元")
        try:
            res = await engine.reorganize_subunits(
                topic_id=str(target["topic_id"]),
                root_concept_id=concept_id,
            )
            obsidian.safe_refresh_topic_links(str(target["topic_id"]))
            return res
        except KeyError:
            raise HTTPException(status_code=404, detail="找不到指定的學習單元")
        except AcpError as exc:
            raise HTTPException(status_code=502, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"自動重排子單元失敗：{exc}")

    @app.post("/api/topics/{topic_id}/reorganize-units")
    async def reorganize_topic_units(
        topic_id: str, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        if not storage.get_topic(topic_id):
            raise HTTPException(status_code=404, detail="找不到該主題")
        try:
            res = await engine.reorganize_subunits(
                topic_id=topic_id,
                root_concept_id=None,
            )
            obsidian.safe_refresh_topic_links(topic_id)
            return res
        except KeyError:
            raise HTTPException(status_code=404, detail="找不到該主題")
        except AcpError as exc:
            raise HTTPException(status_code=502, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"自動重排學習單元失敗：{exc}")

    @app.post("/api/topics/{topic_id}/restore-layout")
    async def restore_topic_layout(
        topic_id: str, body: RestoreLayoutRequest, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        try:
            concepts = storage.restore_subunit_layout(
                topic_id, [item.model_dump() for item in body.snapshot]
            )
            obsidian.safe_refresh_topic_links(topic_id)
            return {"ok": True, "concepts": concepts}
        except KeyError:
            raise HTTPException(status_code=404, detail="找不到該主題")

    @app.delete("/api/concepts/{concept_id}")
    async def delete_concept(
        concept_id: str, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        existing = storage.get_concept(concept_id)
        if not existing:
            raise HTTPException(status_code=404, detail="找不到該單元")
        topic_id = str(existing["topic_id"])
        if not storage.delete_concept(concept_id):
            raise HTTPException(status_code=404, detail="找不到該單元")
        obsidian.safe_refresh_topic_links(topic_id)
        return {"ok": True}

    @app.patch("/api/concepts/{concept_id}")
    async def patch_concept(
        concept_id: str, body: ConceptUpdateRequest, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        payload = body.model_dump(exclude_none=True)
        blueprint_fields = {
            "summary",
            "scope_exclusions",
            "core_mechanisms",
            "context_links",
            "common_misconceptions",
            "analogy",
            "learning_objectives",
        }
        if any(k in payload for k in blueprint_fields) and "blueprint_status" not in payload:
            payload["blueprint_status"] = "edited"
        updated = storage.update_concept(concept_id, payload)
        if not updated:
            raise HTTPException(status_code=404, detail="找不到該概念")
        if "title" in payload:
            obsidian.safe_refresh_topic_links(
                str(updated["topic_id"]),
                ensure_ids=[concept_id],
            )
        else:
            obsidian.safe_push_concept(
                concept_id,
                preserve_disk_explain=("explain_article" not in payload),
                preserve_disk_feynman=(
                    "feynman_notes" not in payload and "feynman_note" not in payload
                ),
                update_moc=True,
            )
        return {"concept": storage.get_concept(concept_id) or updated}

    @app.patch("/api/concepts/{concept_id}/explain")
    async def update_concept_explain(
        concept_id: str, body: ExplainArticleUpdateRequest, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        if not storage.get_concept(concept_id):
            raise HTTPException(status_code=404, detail="找不到該學習單元")
        updated = storage.set_concept_explain_article(concept_id, body.content)
        assert updated is not None
        push_res = obsidian.safe_push_concept(
            concept_id,
            preserve_disk_explain=False,
            preserve_disk_feynman=True,
            update_moc=True,
        )
        fresh = storage.get_concept(concept_id) or updated
        return {
            "concept": fresh,
            "obsidian": push_res.get("links") if push_res else None,
        }

    @app.get("/api/concepts/{concept_id}/obsidian")
    async def get_concept_obsidian(
        concept_id: str,
        ensure: bool = True,
        _user: str = Depends(require_auth),
    ) -> dict[str, Any]:
        c = storage.get_concept(concept_id)
        if not c:
            raise HTTPException(status_code=404, detail="找不到該學習單元")
        t = storage.get_topic(c["topic_id"])
        if not t:
            raise HTTPException(status_code=404, detail="找不到該主題")
        if ensure:
            res = obsidian.sync_concept(concept_id)
            return {
                "synced": res["synced"],
                "changed": res["changed"],
                "changed_fields": res.get("changed_fields") or [],
                "concept": res["concept"],
                "links": res["links"],
            }
        res = obsidian.pull_concept(concept_id)
        fresh = res["concept"]
        return {
            "synced": res["synced"],
            "changed": res["changed"],
            "changed_fields": res.get("changed_fields") or [],
            "concept": fresh,
            "links": obsidian.get_concept_links(t, fresh),
        }

    @app.post("/api/concepts/{concept_id}/obsidian/sync")
    async def sync_concept_obsidian(
        concept_id: str,
        body: ObsidianSyncRequest | None = None,
        _user: str = Depends(require_auth),
    ) -> dict[str, Any]:
        c = storage.get_concept(concept_id)
        if not c:
            raise HTTPException(status_code=404, detail="找不到該學習單元")
        t = storage.get_topic(c["topic_id"])
        if not t:
            raise HTTPException(status_code=404, detail="找不到該主題")
        direction = body.direction if body else "both"
        if direction == "pull":
            res = obsidian.pull_concept(concept_id, force=True)
            fresh = res["concept"]
            return {
                "synced": res["synced"],
                "changed": res["changed"],
                "changed_fields": res.get("changed_fields") or [],
                "concept": fresh,
                "links": obsidian.get_concept_links(t, fresh),
            }
        if direction == "push":
            res = obsidian.push_concept(
                concept_id,
                preserve_disk_explain=False,
                preserve_disk_feynman=False,
                update_moc=True,
            )
            fresh = res["concept"]
            return {
                "synced": res["synced"],
                "changed": True,
                "changed_fields": ["pushed"],
                "concept": fresh,
                "links": res.get("links") or obsidian.get_concept_links(t, fresh),
            }
        res = obsidian.sync_concept(concept_id, force_pull=True)
        return {
            "synced": res["synced"],
            "changed": res["changed"],
            "changed_fields": res.get("changed_fields") or [],
            "concept": res["concept"],
            "links": res["links"],
        }

    @app.get("/api/topics/{topic_id}/obsidian")
    async def get_topic_obsidian(
        topic_id: str, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        t = storage.get_topic(topic_id)
        if not t:
            raise HTTPException(status_code=404, detail="找不到該主題")
        return {"links": obsidian.get_topic_links(t)}

    @app.post("/api/topics/{topic_id}/obsidian/sync")
    async def sync_topic_obsidian(
        topic_id: str, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        if not storage.get_topic(topic_id):
            raise HTTPException(status_code=404, detail="找不到該主題")
        res = obsidian.sync_topic(topic_id, pull_first=True)
        await events.publish({"type": "unit_updated", "topic_id": topic_id})
        return res

    @app.post("/api/concepts/{concept_id}/blueprint/generate")
    async def generate_concept_blueprint(
        concept_id: str,
        body: GenerateBlueprintRequest | None = None,
        _user: str = Depends(require_auth),
    ) -> dict[str, Any]:
        target = storage.get_concept(concept_id)
        if not target:
            raise HTTPException(status_code=404, detail="找不到該學習單元")
        try:
            updated = await engine.generate_unit_blueprint(concept_id, force=True)
        except KeyError:
            raise HTTPException(status_code=404, detail="找不到該學習單元")
        except AcpError as exc:
            raise HTTPException(status_code=502, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"自動補齊單元規格失敗：{exc}")
        obsidian.safe_push_concept(
            concept_id,
            preserve_disk_explain=True,
            preserve_disk_feynman=True,
            update_moc=True,
        )
        await events.publish(
            {
                "type": "unit_updated",
                "topic_id": updated["topic_id"],
                "concept_id": updated["id"],
            }
        )
        job = None
        if body and body.also_research and research_enabled:
            job = await researcher.enqueue(concept_id, force=True)
        return {"concept": storage.get_concept(concept_id) or updated, "job": job}

    @app.post("/api/concepts/{concept_id}/notes")
    async def create_feynman_note(
        concept_id: str, body: FeynmanNoteCreateRequest, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        try:
            obsidian.safe_pull_concept(concept_id)
            note, updated = storage.add_feynman_note(concept_id, body.title, body.content)
            obsidian.safe_push_concept(
                concept_id,
                preserve_disk_explain=True,
                preserve_disk_feynman=False,
                update_moc=True,
            )
            return {"note": note, "concept": storage.get_concept(concept_id) or updated}
        except KeyError:
            raise HTTPException(status_code=404, detail="找不到該學習單元")

    @app.patch("/api/concepts/{concept_id}/notes/{note_id}")
    async def patch_feynman_note(
        concept_id: str,
        note_id: str,
        body: FeynmanNoteUpdateRequest,
        _user: str = Depends(require_auth),
    ) -> dict[str, Any]:
        try:
            note, updated = storage.update_feynman_note(
                concept_id, note_id, title=body.title, content=body.content
            )
            obsidian.safe_push_concept(
                concept_id,
                preserve_disk_explain=True,
                preserve_disk_feynman=False,
                update_moc=True,
            )
            return {"note": note, "concept": storage.get_concept(concept_id) or updated}
        except KeyError:
            raise HTTPException(status_code=404, detail="找不到該費曼筆記")

    @app.delete("/api/concepts/{concept_id}/notes/{note_id}")
    async def remove_feynman_note(
        concept_id: str, note_id: str, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        try:
            updated = storage.delete_feynman_note(concept_id, note_id)
            obsidian.safe_push_concept(
                concept_id,
                preserve_disk_explain=True,
                preserve_disk_feynman=False,
                update_moc=True,
            )
            return {"ok": True, "concept": storage.get_concept(concept_id) or updated}
        except KeyError:
            raise HTTPException(status_code=404, detail="找不到該費曼筆記")

    @app.post("/api/concepts/{concept_id}/review")
    async def submit_concept_review(
        concept_id: str, body: ReviewRecordRequest, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        try:
            res = storage.record_concept_review(concept_id, body.recall_score, body.note)
            return {"review": res, "concept": storage.get_concept(concept_id)}
        except KeyError:
            raise HTTPException(status_code=404, detail="找不到該概念")

    @app.patch("/api/prerequisites/{prereq_id}")
    async def patch_prerequisite(
        prereq_id: str, body: PrerequisiteUpdateRequest, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        p = storage.update_prerequisite(prereq_id, body.status, body.diagnostic_note)
        if not p:
            raise HTTPException(status_code=404, detail="找不到該前置條件")
        return {"prerequisite": p}

    @app.post("/api/topics/{topic_id}/dimensions/override")
    async def override_dimension(
        topic_id: str, body: ManualDimensionOverrideRequest, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        if not storage.get_topic(topic_id):
            raise HTTPException(status_code=404, detail="找不到該主題")
        updated = storage.set_dimension_score(
            topic_id=topic_id,
            concept_id=body.concept_id or "",
            dimension=body.dimension,
            score=body.score,
            evidence_quote=body.note,
            reasoning="學習者手動覆寫",
            source="manual_override",
        )
        return {"dimension": updated, "rollup": storage.get_topic_dimension_rollup(topic_id)}

    @app.post("/api/topics/{topic_id}/misconceptions")
    async def create_misconception(
        topic_id: str, body: MisconceptionCreateRequest, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        m = storage.add_misconception(
            topic_id, body.description, body.concept_id, body.evidence_quote
        )
        return {"misconception": m}

    @app.patch("/api/misconceptions/{mid}")
    async def patch_misconception(
        mid: str, body: MisconceptionUpdateRequest, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        m = storage.update_misconception(mid, body.status, body.resolution_note)
        if not m:
            raise HTTPException(status_code=404, detail="找不到該誤區")
        return {"misconception": m}

    @app.post("/api/topics/{topic_id}/questions")
    async def create_question(
        topic_id: str, body: UnresolvedQuestionRequest, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        q = storage.add_unresolved_question(topic_id, body.question, body.concept_id)
        return {"question": q}

    @app.patch("/api/questions/{qid}")
    async def patch_question(
        qid: str, body: UnresolvedQuestionUpdateRequest, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        q = storage.update_unresolved_question(qid, body.status, body.answer_note)
        if not q:
            raise HTTPException(status_code=404, detail="找不到該問題")
        return {"question": q}

    # ---------------- Messages & Audits (with 1-Click Veto) ----------------
    @app.get("/api/topics/{topic_id}/messages")
    async def get_messages(
        topic_id: str,
        concept_id: str | None = None,
        limit: int = 80,
        _user: str = Depends(require_auth),
    ) -> dict[str, Any]:
        return {"messages": storage.list_messages(topic_id, concept_id=concept_id, limit=limit)}

    @app.delete("/api/messages/{message_id}")
    async def delete_single_message(
        message_id: str, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        if not storage.delete_message(message_id):
            raise HTTPException(status_code=404, detail="找不到該對話訊息")
        return {"ok": True}

    @app.delete("/api/topics/{topic_id}/messages")
    async def clear_messages(
        topic_id: str,
        concept_id: str | None = None,
        _user: str = Depends(require_auth),
    ) -> dict[str, Any]:
        deleted = storage.clear_messages(topic_id, concept_id=concept_id)
        return {"ok": True, "deleted": deleted}

    @app.get("/api/topics/{topic_id}/audits")
    async def list_audits(
        topic_id: str, limit: int = 20, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        return {"audits": storage.list_audits(topic_id, limit=limit)}

    @app.post("/api/audits/{audit_id}/veto")
    async def veto_audit(audit_id: str, _user: str = Depends(require_auth)) -> dict[str, Any]:
        aud = storage.veto_audit(audit_id)
        if not aud:
            raise HTTPException(status_code=404, detail="找不到該稽核紀錄")
        await events.publish({"type": "assessment_audit", "audit": aud})
        return {"audit": aud}

    # ---------------- Streaming Mentor Chat (Teacher SSE + Mobile-Resilient Background Job Tracking) ----------------
    @app.get("/api/chat/status")
    async def chat_status(
        topic_id: str,
        concept_id: str | None = None,
        _user: str = Depends(require_auth),
    ) -> dict[str, Any]:
        if not storage.get_topic(topic_id):
            raise HTTPException(status_code=404, detail="找不到該主題")
        _prune_chat_jobs()
        key = _chat_job_key(topic_id, concept_id)
        job = chat_jobs.get(key)
        concept = storage.get_concept(concept_id) if concept_id else None
        msgs = storage.list_messages(topic_id, concept_id=concept_id, limit=12)
        latest_mentor = next((m for m in reversed(msgs) if m.get("role") == "mentor"), None)
        base: dict[str, Any] = {
            "status": "idle",
            "command": None,
            "started_at": None,
            "updated_at": None,
            "partial_text": "",
            "error": None,
            "explain_saved": False,
            "obsidian_synced": False,
            "mentor_message_id": latest_mentor["id"] if latest_mentor else None,
            "latest_mentor_created_at": latest_mentor["created_at"] if latest_mentor else None,
            "has_explain_article": bool((concept or {}).get("explain_article", "").strip()),
            "explain_updated_at": (concept or {}).get("explain_updated_at") or None,
        }
        if job:
            base.update(
                {
                    "status": job.get("status", "idle"),
                    "command": job.get("command"),
                    "started_at": job.get("started_at"),
                    "updated_at": job.get("updated_at"),
                    "partial_text": job.get("partial_text", "") if job.get("status") == "running" else "",
                    "error": job.get("error"),
                    "explain_saved": bool(job.get("explain_saved")),
                    "obsidian_synced": bool(job.get("obsidian_synced")),
                    "mentor_message_id": job.get("mentor_message_id") or base["mentor_message_id"],
                }
            )
        return base

    @app.post("/api/chat/stream")
    async def chat_stream(
        body: ChatTurnRequest,
        request: Request,
        _user: str = Depends(require_auth),
    ):
        if not storage.get_topic(body.topic_id):
            raise HTTPException(status_code=404, detail="找不到該主題")

        _prune_chat_jobs()
        key = _chat_job_key(body.topic_id, body.concept_id)
        chunk_queue: asyncio.Queue[tuple[str, Any]] = asyncio.Queue()
        existing = chat_jobs.get(key)

        if (
            existing
            and existing.get("status") == "running"
            and (time.time() - float(existing.get("updated_at") or 0) < 480)
        ):
            # Re-attach seamlessly to in-flight generation instead of duplicating LLM calls
            job = existing
            if job.get("partial_text"):
                chunk_queue.put_nowait(("text", job["partial_text"]))
            job["subscribers"].append(chunk_queue)
        else:
            now = time.time()
            job = {
                "topic_id": body.topic_id,
                "concept_id": body.concept_id,
                "command": body.command,
                "status": "running",
                "partial_text": "",
                "started_at": now,
                "updated_at": now,
                "error": None,
                "explain_saved": False,
                "obsidian_synced": False,
                "mentor_message_id": None,
                "subscribers": [chunk_queue],
            }
            chat_jobs[key] = job

            def _fanout(kind: str, payload: Any) -> None:
                for q in list(job["subscribers"]):
                    try:
                        q.put_nowait((kind, payload))
                    except Exception:
                        pass

            async def _on_delta(kind: str, text: str) -> None:
                job["updated_at"] = time.time()
                if kind == "text" and text:
                    job["partial_text"] = f"{job['partial_text']}{text}"
                _fanout(kind, text)

            async def _runner() -> None:
                try:
                    if body.concept_id:
                        obsidian.safe_pull_concept(body.concept_id)
                    res = await engine.run_teacher_turn(
                        topic_id=body.topic_id,
                        concept_id=body.concept_id,
                        command=body.command,
                        user_message=body.message,
                        closed_book=body.closed_book,
                        capstone_index=body.capstone_index,
                        on_delta=_on_delta,
                    )
                    obsidian_synced = False
                    obsidian_note_url = ""
                    if body.concept_id and res.get("explain_saved"):
                        push_res = obsidian.safe_push_concept(
                            body.concept_id,
                            preserve_disk_explain=False,
                            preserve_disk_feynman=True,
                            update_moc=True,
                        )
                        if push_res and push_res.get("synced"):
                            obsidian_synced = True
                            obsidian_note_url = str(
                                (push_res.get("links") or {}).get("explain_url") or ""
                            )
                    res["obsidian_synced"] = obsidian_synced
                    res["obsidian_note_url"] = obsidian_note_url
                    # Spawn background Assessor so we DO NOT block the learner's next turn!
                    if res["should_assess"]:
                        a_task = asyncio.create_task(
                            engine.run_background_assessor(
                                topic_id=body.topic_id,
                                concept_id=body.concept_id,
                                message_id=res["mentor_message"]["id"],
                                user_message=body.message,
                                teacher_reply=res["mentor_message"]["content"],
                                command=res["effective_command"],
                            )
                        )
                        bg_tasks.add(a_task)
                        a_task.add_done_callback(bg_tasks.discard)

                    done_payload = {
                        "user_message": res["user_message"],
                        "mentor_message": res["mentor_message"],
                        "strategies": res["strategies"],
                        "offline_fallback": res["offline_fallback"],
                        "assessor_pending": res["should_assess"],
                        "explain_saved": bool(res.get("explain_saved")),
                        "obsidian_synced": obsidian_synced,
                        "obsidian_note_url": obsidian_note_url,
                    }
                    job["status"] = "done"
                    job["updated_at"] = time.time()
                    job["explain_saved"] = bool(res.get("explain_saved"))
                    job["obsidian_synced"] = obsidian_synced
                    job["mentor_message_id"] = res["mentor_message"]["id"]
                    job["partial_text"] = ""
                    _fanout("done", done_payload)

                    # Broadcast globally so mobile/PWA clients that lost the SSE stream auto-sync immediately
                    await events.publish(
                        {
                            "type": "chat_turn_done",
                            "topic_id": body.topic_id,
                            "concept_id": body.concept_id,
                            "command": res["effective_command"],
                            "explain_saved": bool(res.get("explain_saved")),
                            "obsidian_synced": obsidian_synced,
                            "mentor_message_id": res["mentor_message"]["id"],
                        }
                    )
                except Exception as exc:
                    logger.exception("chat_stream runner failed")
                    job["status"] = "error"
                    job["updated_at"] = time.time()
                    job["error"] = str(exc)
                    job["partial_text"] = ""
                    _fanout("error", {"detail": str(exc)})
                    await events.publish(
                        {
                            "type": "chat_turn_error",
                            "topic_id": body.topic_id,
                            "concept_id": body.concept_id,
                            "detail": str(exc),
                        }
                    )

            runner_task = asyncio.create_task(_runner())
            bg_tasks.add(runner_task)
            runner_task.add_done_callback(bg_tasks.discard)

        async def sse_gen() -> AsyncGenerator[str, None]:
            try:
                while True:
                    try:
                        kind, payload = await asyncio.wait_for(chunk_queue.get(), timeout=8.0)
                    except asyncio.TimeoutError:
                        if await request.is_disconnected():
                            break
                        yield ": keepalive\n\n"
                        continue
                    if kind == "text":
                        yield _sse_pack("text_delta", {"delta": payload})
                    elif kind == "thought":
                        yield _sse_pack("thought_delta", {"delta": payload})
                    elif kind == "done":
                        yield _sse_pack("done", payload)
                        break
                    elif kind == "error":
                        yield _sse_pack("error", payload)
                        break
            finally:
                try:
                    job["subscribers"].remove(chunk_queue)
                except ValueError:
                    pass

        return StreamingResponse(
            sse_gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    # ---------------- Sandboxed Interactive Widgets ----------------
    @app.get("/api/topics/{topic_id}/widgets")
    async def list_widgets(
        topic_id: str,
        concept_id: str | None = None,
        _user: str = Depends(require_auth),
    ) -> dict[str, Any]:
        return {"widgets": storage.list_widgets(topic_id, concept_id=concept_id)}

    @app.post("/api/widgets")
    async def pin_widget(
        body: WidgetPinRequest, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        if not storage.get_topic(body.topic_id):
            raise HTTPException(status_code=404, detail="找不到該主題")
        w = storage.save_widget(
            topic_id=body.topic_id,
            concept_id=body.concept_id,
            title=body.title,
            description=body.description,
            html_content=body.html_content,
            source=body.source,
            pinned=True,
        )
        return {"widget": w}

    @app.patch("/api/widgets/{widget_id}")
    async def toggle_widget(
        widget_id: str, body: WidgetTogglePinRequest, _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        w = storage.toggle_widget_pin(widget_id, body.pinned)
        if not w:
            raise HTTPException(status_code=404, detail="找不到該互動元件")
        return {"widget": w}

    @app.delete("/api/widgets/{widget_id}")
    async def delete_widget(widget_id: str, _user: str = Depends(require_auth)) -> dict[str, Any]:
        if not storage.delete_widget(widget_id):
            raise HTTPException(status_code=404, detail="找不到該互動元件")
        return {"ok": True}

    # ---------------- NotebookLM-style per-unit Sources ----------------
    def _require_concept(concept_id: str) -> dict[str, Any]:
        c = storage.get_concept(concept_id)
        if not c:
            raise HTTPException(status_code=404, detail="找不到該學習單元")
        return c

    @app.get("/api/concepts/{concept_id}/sources")
    async def list_unit_sources(concept_id: str, _user: str = Depends(require_auth)) -> dict[str, Any]:
        _require_concept(concept_id)
        return {
            "sources": [s for s in storage.list_unit_sources(concept_id) if s["status"] == "ready"],
            "job": storage.get_research_job(concept_id),
            "tier_labels": TIER_LABELS,
            "research_enabled": research_enabled,
        }

    @app.get("/api/topics/{topic_id}/sources-overview")
    async def topic_sources_overview(topic_id: str, _user: str = Depends(require_auth)) -> dict[str, Any]:
        if not storage.get_topic(topic_id):
            raise HTTPException(status_code=404, detail="找不到該主題")
        return {"units": storage.topic_source_overview(topic_id), "research_enabled": research_enabled}

    @app.post("/api/concepts/{concept_id}/research")
    async def research_unit(concept_id: str, _user: str = Depends(require_auth)) -> dict[str, Any]:
        _require_concept(concept_id)
        if not research_enabled:
            raise HTTPException(status_code=503, detail="來源研究功能未啟用")
        job = await researcher.enqueue(concept_id, force=True)
        return {"job": job}

    @app.post("/api/topics/{topic_id}/research-missing")
    async def research_missing(topic_id: str, _user: str = Depends(require_auth)) -> dict[str, Any]:
        if not storage.get_topic(topic_id):
            raise HTTPException(status_code=404, detail="找不到該主題")
        if not research_enabled:
            raise HTTPException(status_code=503, detail="來源研究功能未啟用")
        overview = storage.topic_source_overview(topic_id)
        queued = 0
        for c in storage.list_concepts(topic_id):
            info = overview.get(c["id"]) or {}
            if info.get("enabled_count", 0) > 0 or info.get("research_status") in ("queued", "specifying", "searching", "fetching", "selecting"):
                continue
            await researcher.enqueue(c["id"], force=True)
            queued += 1
        return {"queued": queued}

    @app.get("/api/sources/{source_id}")
    async def get_source_detail(source_id: str, _user: str = Depends(require_auth)) -> dict[str, Any]:
        src = storage.get_unit_source(source_id)
        if not src:
            raise HTTPException(status_code=404, detail="找不到該來源")
        return {"source": src, "chunks": storage.list_source_chunks(source_id)}

    # ---------------- Local faster-whisper Audio Transcription ----------------
    @app.post("/api/audio/transcribe")
    async def audio_transcribe(
        file: UploadFile = File(...), _user: str = Depends(require_auth)
    ) -> dict[str, Any]:
        if not whisper_available():
            raise HTTPException(
                status_code=503, detail="本機 Whisper 不可用，請改用瀏覽器語音輸入"
            )
        raw = await file.read()
        try:
            text = await transcribe_audio_bytes(raw, file.filename or "voice.webm")
            return {"text": text, "engine": "faster-whisper"}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc))

    # ---------------- Static SPA & PWA Serving ----------------
    if STATIC_DIR.is_dir() and (STATIC_DIR / "index.html").is_file():
        assets_dir = STATIC_DIR / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        static_root_resolved = STATIC_DIR.resolve()

        @app.api_route("/{full_path:path}", methods=["GET", "HEAD"])
        async def spa_fallback(full_path: str):
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="Not Found")
            candidate = (STATIC_DIR / full_path).resolve()
            if (
                full_path
                and candidate.is_file()
                and str(candidate).startswith(str(static_root_resolved))
            ):
                if candidate.name == "sw.js":
                    return FileResponse(
                        str(candidate),
                        media_type="application/javascript",
                        headers={
                            "Cache-Control": "no-cache, no-store, must-revalidate",
                            "Service-Worker-Allowed": "/",
                        },
                    )
                if candidate.suffix == ".webmanifest":
                    return FileResponse(
                        str(candidate),
                        media_type="application/manifest+json",
                        headers={"Cache-Control": "no-cache"},
                    )
                if candidate.suffix in {".png", ".svg", ".ico"}:
                    return FileResponse(
                        str(candidate),
                        headers={"Cache-Control": "public, max-age=86400"},
                    )
                return FileResponse(str(candidate))
            return FileResponse(
                str(STATIC_DIR / "index.html"),
                headers={"Cache-Control": "no-cache, no-store, must-revalidate"},
            )
    else:
        @app.get("/")
        async def root_placeholder():
            return JSONResponse(
                {
                    "service": "CS Learning Mentor OS",
                    "detail": "Frontend build not found in backend/cs_mentor/static yet.",
                }
            )

    return app
