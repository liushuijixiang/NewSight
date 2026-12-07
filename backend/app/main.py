"""FastAPI surface for NewSight.

Run:  python -m uvicorn backend.app.main:app --port 8787
"""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .config import DATA_DIR, ROOT, settings
from .db import Database
from .feed import FeedService
from .memory import ReadMemory
from .quality import Answer, score_answer
from .radar import Radar
from .topics import TopicStore
from .zhihu_api import ZhihuClient

DASHBOARD_DIR = ROOT / "dashboard"

db = Database(settings.db_path)
client = ZhihuClient(settings, db)
memory = ReadMemory(db, ratio_gate=settings.substantive_change_ratio,
                    char_gate=settings.substantive_change_chars)
topics = TopicStore(db, settings)
radar = Radar(settings, db, client)
feed = FeedService(db, settings, client, memory, topics, radar)

app = FastAPI(title="NewSight API", version="0.1.0",
              description="基于阅读记忆的智能知乎热榜 —— 本地优先")

app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"(chrome-extension://.*|http://localhost(:\d+)?|http://127\.0\.0\.1(:\d+)?)",
    allow_methods=["*"],
    allow_headers=["*"],
)


# --------------------------------------------------------------------- models
class ReadPayload(BaseModel):
    answer_id: str
    question_id: str = ""
    title: str = ""
    url: str = ""
    author: str = ""
    body: str = ""
    excerpt: str = ""
    source: str = "extension"


class CheckPayload(BaseModel):
    body: str


class EvaluatePayload(BaseModel):
    text: str
    title: str = ""
    author: str = ""
    authority: str = ""
    votes: int = 0
    comments: int = 0
    created_at: int = 0


class ScanPayload(BaseModel):
    hn_limit: int = 12
    arxiv_limit: int = 6
    max_events: int = 8


# ------------------------------------------------------------------- endpoints
@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "service": "newsight", "version": "0.1.0",
            "data_dir": str(DATA_DIR)}


@app.get("/api/status")
def status() -> dict:
    return {"api": client.status(), "read": memory.stats(),
            "feed_modes": ["all", "latest", "external", "new_answers",
                           "topic_updates", "high_quality", "read", "filtered"],
            "thresholds": {
                "substantive_change_ratio": settings.substantive_change_ratio,
                "substantive_change_chars": settings.substantive_change_chars,
                "valid_answer_quality_gate": settings.valid_answer_quality_gate,
                "radar_injection_gate": settings.radar_injection_gate,
                "exhausted_coverage": settings.exhausted_coverage,
                "stale_after_hours": settings.stale_after_hours,
            },
            "weights": {"quality": settings.quality.normalized().as_dict(),
                        "topic": settings.topic.__dict__}}


@app.get("/api/feed")
def get_feed(mode: str = Query("all"), sort: str = Query("rank"),
             limit: int = Query(80, ge=1, le=300),
             include_read: bool = Query(False)) -> dict:
    return feed.build(mode=mode, sort=sort, limit=limit, include_read=include_read)


@app.get("/api/digest")
def get_digest() -> dict:
    return feed.digest()


@app.post("/api/refresh/hotlist")
def refresh_hotlist(limit: int = Query(30, ge=1, le=30), search_top: int = Query(0, ge=0, le=8),
                    force: bool = Query(False)) -> dict:
    result = feed.refresh_hot_list(limit=limit, search_top=search_top, force=force)
    if not result.get("ok"):
        return JSONResponse(status_code=503, content=result)
    return result


@app.post("/api/radar/scan")
def radar_scan(payload: ScanPayload | None = None) -> dict:
    p = payload or ScanPayload()
    result = radar.run(hn_limit=p.hn_limit, arxiv_limit=p.arxiv_limit,
                       max_events=p.max_events)
    for outcome in result["injected"]:
        if outcome.get("topic_id"):
            topics.upsert(topic_id=outcome["topic_id"],
                          title=(outcome.get("best_answer") or {}).get("title", ""),
                          url=(outcome.get("best_answer") or {}).get("url", ""),
                          origin="radar", external_heat=outcome["importance"],
                          external_event_new=True, valid_new_answers=1,
                          avg_quality=outcome["best_quality"]["score"] if outcome.get("best_quality") else 0)
            topics.record_external_event(outcome["topic_id"], outcome["importance"],
                                         outcome["event"]["title"])
    return result


@app.get("/api/external")
def external(limit: int = Query(30, ge=1, le=200)) -> dict:
    return {"items": radar.recent_events(limit)}


@app.get("/api/topics")
def list_topics(limit: int = Query(80, ge=1, le=500)) -> dict:
    return {"items": topics.list(limit)}


@app.get("/api/topics/{topic_id}")
def topic_detail(topic_id: str) -> dict:
    t = topics.get(topic_id)
    if not t:
        raise HTTPException(404, "topic not found")
    answers = db.query(
        "SELECT answer_id, title, url, author, quality, quality_grade, vote_count,"
        " comment_count, created_at FROM answers_seen WHERE topic_id=? "
        "ORDER BY quality DESC LIMIT 50", (topic_id,))
    for a in answers:
        a["read"] = memory.is_read(a["answer_id"])
    return {"topic": t, "answers": answers,
            "events": topics.transitions(topic_id, 30),
            "reads": db.query("SELECT answer_id, first_read_at, last_read_at, update_state,"
                              " last_change_kind FROM read_answers WHERE question_id=?",
                              (topic_id,))}


@app.post("/api/topics/{topic_id}/restore")
def restore_topic(topic_id: str) -> dict:
    t = topics.set_flag(topic_id, restored=True, muted=False)
    if not t:
        raise HTTPException(404, "topic not found")
    return t


@app.post("/api/topics/{topic_id}/mute")
def mute_topic(topic_id: str) -> dict:
    t = topics.set_flag(topic_id, muted=True)
    if not t:
        raise HTTPException(404, "topic not found")
    return t


@app.get("/api/read")
def list_read(include_hidden: bool = True, limit: int = Query(200, ge=1, le=500),
              offset: int = Query(0, ge=0)) -> dict:
    return {"items": memory.list(include_hidden=include_hidden, limit=limit, offset=offset),
            "stats": memory.stats()}


@app.get("/api/read/export")
def export_read() -> dict:
    """Portable read-memory dump. Contains no credentials, only what the user read."""
    from .i18n import source_label
    rows = db.query(
        "SELECT answer_id, question_id, question_title, author, first_read_at, "
        "last_read_at, read_count, summary, source, update_state, last_change_kind "
        "FROM read_answers ORDER BY last_read_at DESC")
    for r in rows:
        r["source_label"] = source_label(r.get("source"))
    return {"version": 1, "exported_at": int(__import__("time").time()), "items": rows,
            "note": "只包含阅读记录与摘要，不含任何登录凭证。"}


class ImportPayload(BaseModel):
    items: list[dict] = Field(default_factory=list)
    source: str = "import"


@app.post("/api/read/import")
def import_read(payload: ImportPayload) -> dict:
    """Merge another machine's read memory (P2: multi-source memory).

    Rows are validated first; a single bad row aborts the whole import so we never
    write a half-imported history.
    """
    from .i18n import normalize_import_row
    if not payload.items:
        raise HTTPException(422, "items 不能为空")
    cleaned, errors = [], []
    for idx, row in enumerate(payload.items):
        try:
            cleaned.append(normalize_import_row(row))
        except ValueError as exc:
            errors.append({"index": idx, "error": str(exc)})
    if errors:
        raise HTTPException(422, {"message": "导入数据校验失败，未写入任何记录", "errors": errors[:20]})

    imported, merged = 0, 0
    for row in cleaned:
        existing = memory.get(row["answer_id"])
        if existing:
            merged += 1
            continue
        from .quality import Answer as _A
        memory.record_read(
            _A(answer_id=row["answer_id"], question_id=row["question_id"],
               title=row["title"], excerpt=row["title"], url=row["url"],
               author=row["author"]),
            body=row["title"], source=payload.source or "import")
        imported += 1
    return {"imported": imported, "already_present": merged,
            "source": payload.source, "note": "已存在的回答不会被覆盖，避免覆盖本机更新的内容。"}


@app.post("/api/read")
def record_read(payload: ReadPayload) -> dict:
    qid = payload.question_id
    if not qid:
        import re
        m = re.search(r"/question/(\d+)", payload.url or "")
        qid = m.group(1) if m else ""
    a = Answer(answer_id=payload.answer_id, question_id=qid, title=payload.title,
               excerpt=payload.excerpt or payload.body, url=payload.url,
               author=payload.author, content_type="Answer")
    outcome = memory.record_read(a, body=payload.body or payload.excerpt,
                                 source=payload.source)
    if payload.source == 'extension' and payload.body:
        # The extension sends normalized text from the page the user viewed.
        # Keep it with an already-known answer so the inline reader can use it.
        db.execute('UPDATE answers_seen SET body=? WHERE answer_id=?',
                   (payload.body, payload.answer_id))
    if qid:
        total = db.query_one("SELECT COUNT(*) c FROM answers_seen WHERE topic_id=?",
                             (qid,))
        topics.upsert(topic_id=qid, title=payload.title,
                      url=f"https://www.zhihu.com/question/{qid}", origin="extension",
                      read_coverage=memory.coverage(qid, int((total or {}).get("c") or 1)))
    return {"answer_id": outcome.answer_id, "is_new": outcome.is_new,
            "hidden": outcome.hidden, "read_count": outcome.read_count,
            "change": outcome.change.as_dict()}


@app.post("/api/read/{answer_id}/check")
def check_update(answer_id: str, payload: CheckPayload) -> dict:
    change = memory.check_update(answer_id, payload.body)
    if change is None:
        raise HTTPException(404, "answer not tracked")
    return {"answer_id": answer_id, "change": change.as_dict(),
            "hidden": memory.should_fold(answer_id)}


@app.post("/api/read/{answer_id}/restore")
def restore_read(answer_id: str) -> dict:
    if not memory.restore(answer_id):
        raise HTTPException(404, "answer not tracked")
    return memory.get(answer_id)


@app.post("/api/read/{answer_id}/hide")
def hide_read(answer_id: str) -> dict:
    if not memory.rehide(answer_id):
        raise HTTPException(404, "answer not tracked")
    return memory.get(answer_id)


@app.delete("/api/read/{answer_id}")
def forget_read(answer_id: str) -> dict:
    if not memory.forget(answer_id):
        raise HTTPException(404, "answer not tracked")
    return {"deleted": answer_id}


@app.post("/api/read/clear")
def clear_read() -> dict:
    return {"deleted": memory.clear()}


@app.get("/api/search")
def zhihu_search(q: str = Query(..., min_length=1), count: int = Query(10, ge=1, le=10)) -> dict:
    res = client.zhihu_search(q, count=count)
    items = [dict(item, data_source=res.source) for item in res.items()]
    return {"query": q, "provenance": res.provenance(), "items": items}


@app.post("/api/evaluate")
def evaluate(payload: EvaluatePayload) -> dict:
    a = Answer(answer_id="adhoc", question_id="", title=payload.title, excerpt=payload.text,
               url="", author=payload.author, authority=payload.authority,
               votes=payload.votes, comments=payload.comments,
               created_at=payload.created_at)
    from .db import now as _now
    return score_answer(a, settings=settings, now_ts=_now()).as_dict()


@app.get("/api/topic/{topic_id}/ingest")
def ingest(topic_id: str, count: int = Query(10, ge=1, le=10)) -> dict:
    return feed.ingest_question(topic_id, count=count)


@app.get("/api/events")
def events(limit: int = Query(60, ge=1, le=300)) -> dict:
    return {"items": topics.transitions(limit=limit)}


# ---------------------------------------------------------------- static site
from .p2 import build_links, build_profile, profile_boost  # noqa: E402
from .reader import register as register_reader  # noqa: E402

register_reader(app, db, memory, topics, client)


@app.get("/api/profile")
def get_profile(limit: int = Query(18, ge=1, le=60)) -> dict:
    return build_profile(db, top_n=limit)


@app.get("/api/links")
def get_links(limit: int = Query(25, ge=1, le=100)) -> dict:
    return build_links(db, max_pairs=limit)

if DASHBOARD_DIR.exists():
    assets_dir = DASHBOARD_DIR / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(DASHBOARD_DIR / "index.html")

    @app.get("/favicon.ico")
    def favicon():
        from fastapi import Response
        svg = (b'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">'
               b'<rect width="32" height="32" rx="6" fill="#1c1b1a"/>'
               b'<circle cx="16" cy="16" r="7" fill="none" stroke="#fbfaf8" stroke-width="2"/>'
               b'<path d="M21 21 L26 26" stroke="#fbfaf8" stroke-width="2"/></svg>')
        return Response(content=svg, media_type="image/svg+xml")

    @app.get("/app.js")
    def appjs() -> FileResponse:
        return FileResponse(DASHBOARD_DIR / "app.js")

    @app.get("/styles.css")
    def styles() -> FileResponse:
        return FileResponse(DASHBOARD_DIR / "styles.css")
