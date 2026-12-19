"""PaperWeave local web application (Flask + SQLite + SSE).

Run:  python app.py [--port 5180] [--no-browser]
Data: ./data (override with PAPERWEAVE_DATA); API keys stay in data/settings.json.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import logging
import os
import queue
import re
import shutil
import sys
import threading
import time
import traceback
import webbrowser
from collections import defaultdict
from pathlib import Path
from urllib.parse import quote, urlsplit

from itsdangerous import BadData, URLSafeTimedSerializer
from flask import Flask, Response, jsonify, request, send_from_directory, stream_with_context

import db as dbm
import engine
import exporters
import llm
import parsers
import providers
import qa
import snapshots
import sentence_review
import seed as seed_mod
import settings as settings_mod
import writing
from coordinator import Coordinator, ConflictError

ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "static"
DATA_DIR = Path(os.environ.get("PAPERWEAVE_DATA") or (ROOT / "data")).resolve()
MAX_UPLOAD_BYTES = parsers.MAX_FILE_BYTES

app = Flask(__name__, static_folder=str(STATIC_DIR), static_url_path="/static")
app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES + 2 * 1024 * 1024
app.json.ensure_ascii = False

# Sign only the checked rewrite, never provider credentials or prompts.
# Discarding a preview needs no database write or server-side cleanup.
_suggestions = URLSafeTimedSerializer(os.urandom(32), salt="paperweave.rewrite.v1")

# ---------------------------------------------------------------------------
# Initialise storage, SSE hub, coordinator
# ---------------------------------------------------------------------------

DATA_DIR.mkdir(parents=True, exist_ok=True)
dbm.init(str(DATA_DIR / "paperweave.db"))
settings_mod.init(str(DATA_DIR))

_subs_lock = threading.Lock()
_subscribers: dict[str, list[queue.Queue]] = defaultdict(list)


def publish(paper_id: str, payload: dict) -> None:
    data = json.dumps(payload, ensure_ascii=False)
    with _subs_lock:
        queues = list(_subscribers.get(paper_id, []))
    for q in queues:
        try:
            q.put_nowait(data)
        except queue.Full:
            pass


coordinator = Coordinator(publish)
coordinator.recover_stale()

VERSION = "1.7.0"


@app.before_request
def guard_local_service():
    # This is a single-user desktop service. Reject untrusted hostnames even
    # when a browser resolves them to a loopback address.
    try:
        host = urlsplit(request.host_url)
        if host.hostname not in ("127.0.0.1", "localhost", "::1") or host.username is not None:
            return api_error("仅接受本机地址。", 403)
        if request.path.startswith("/api/"):
            origin = request.headers.get("Origin")
            if origin and origin != request.host_url.rstrip("/"):
                return api_error("不允许跨来源访问本机接口。", 403)
            if request.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
                return api_error("请从本机工作台发起请求。", 403)
    except ValueError:
        return api_error("请求地址无效。", 400)


@app.after_request
def private_response(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
        "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    )
    if request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


def _maybe_seed_demo() -> None:
    marker = DATA_DIR / ".seeded_demo"
    if marker.exists():
        return
    try:
        with dbm.db() as conn:
            n = conn.execute("SELECT COUNT(*) AS c FROM papers").fetchone()["c"]
        if n == 0:
            seed_mod.seed_demo(str(DATA_DIR))
        marker.write_text("seeded", encoding="utf-8")
    except Exception:
        traceback.print_exc()


if os.environ.get("PAPERWEAVE_NO_SEED") != "1":
    _maybe_seed_demo()


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def api_error(message: str, status: int = 400, code: str | None = None):
    payload = {"error": message}
    if code:
        payload["code"] = code
    return jsonify(payload), status


def json_body() -> dict:
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else {}


def count_en_words(text: str) -> int:
    return len(re.findall(r"[A-Za-z0-9]+(?:['’\-][A-Za-z0-9]+)*", text or ""))


def count_zh_chars(text: str) -> int:
    return len(re.findall(r"[\u4e00-\u9fff]", text or ""))


def clamp_str(value, limit: int, default: str = "") -> str:
    if value is None:
        return default
    return str(value).strip()[:limit]


def compute_stats(paper_id: str, segments: list[dict]) -> dict:
    visible = [s for s in segments if s.get("kind") != "locked" and not (s.get("meta") or {}).get("hidden")]
    content = [s for s in visible if (s.get("en") or "").strip() or (s.get("zh") or "").strip()]
    total = len(content)
    synced = sum(1 for s in content if s.get("sync_state") == "synced")
    errors = sum(1 for s in content if s.get("sync_state") == "error")
    translating = sum(1 for s in content if s.get("sync_state") == "translating")
    untranslated = sum(1 for s in content if s.get("sync_state") == "untranslated")
    words_en = sum(count_en_words(s.get("en") or "") for s in visible)
    chars_zh = sum(count_zh_chars(s.get("zh") or "") for s in visible)
    edited_en = sum(
        1
        for s in visible
        if (s.get("en_source") or "").strip()
        and (s.get("en") or "").strip()
        and (s.get("en") or "").strip() != (s.get("en_source") or "").strip()
    )
    with dbm.db() as conn:
        polished = conn.execute(
            "SELECT COUNT(DISTINCT r.segment_id) AS c FROM revisions r JOIN segments s ON s.id=r.segment_id "
            "WHERE r.paper_id=? AND r.action IN ('manual','humanize','polish','restore') AND s.kind!='locked'",
            (paper_id,),
        ).fetchone()["c"]
    analysis = writing.analyze_document(visible)
    return {
        "total": total,
        "synced": synced,
        "pending": total - synced,
        "errors": errors,
        "translating": translating,
        "untranslated": untranslated,
        "percent": int(round(synced / total * 100)) if total else 0,
        "words_en": words_en,
        "chars_zh": chars_zh,
        "polished": int(polished),
        "edited_en": edited_en,
        "ai_score": analysis["overall"]["score"],
        "ai_label": analysis["overall"]["label"],
    }


def paper_payload(paper_id: str, include_segments: bool = False) -> dict | None:
    row = dbm.get_paper_row(paper_id)
    if not row:
        return None
    segments = dbm.get_segments(paper_id, include_hidden=False)
    stats = compute_stats(paper_id, segments)
    out = {"paper": dbm.serialize_paper(row, stats)}
    if include_segments:
        out["segments"] = segments
        out["glossary"] = dbm.get_glossary(paper_id)
        out["job"] = coordinator.active_job(paper_id)
    return out


def _refresh_title_paper(conn, paper_id: str, now: str, en: str, zh: str, fallback: str) -> None:
    title = (en or "").strip() or (zh or "").strip() or fallback or "未命名论文"
    conn.execute("UPDATE papers SET title=?, updated_at=? WHERE id=?", (title[:300], now, paper_id))


# ---------------------------------------------------------------------------
# Static shell / health
# ---------------------------------------------------------------------------

@app.after_request
def _headers(resp):
    if request.path.startswith("/api/") or request.path == "/":
        resp.headers["Cache-Control"] = "no-store"
    else:
        resp.headers["Cache-Control"] = "no-cache"
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp


@app.get("/")
def index():
    return send_from_directory(str(STATIC_DIR), "index.html")


@app.get("/favicon.ico")
def favicon():
    return send_from_directory(str(STATIC_DIR), "favicon.svg", mimetype="image/svg+xml")


@app.get("/api/papers/<paper_id>/assets/<path:relpath>")
def paper_asset(paper_id: str, relpath: str):
    """Serve extracted figure assets (uploads/<paper_id>/blocks/...)."""
    if not re.fullmatch(r"[a-f0-9]{12}", paper_id) or not re.fullmatch(
        r"blocks/[a-zA-Z0-9_-]+\.(?:png|jpe?g|gif|bmp|webp|tiff)", relpath, re.I
    ):
        return api_error("图片资源不存在。", 404)
    base = (DATA_DIR / "uploads" / paper_id).resolve()
    target = (base / relpath).resolve()
    try:
        target.relative_to(base)
    except ValueError:
        return api_error("资源路径无效。", 404)
    if not target.is_file():
        return api_error("图片资源不存在。", 404)
    return send_from_directory(str(target.parent), target.name, max_age=3600)


@app.get("/api/health")
def health():
    s = settings_mod.load_settings()
    with dbm.db() as conn:
        count = conn.execute("SELECT COUNT(*) AS c FROM papers").fetchone()["c"]
    return jsonify(
        {
            "ok": True,
            "app": "PaperWeave",
            "version": VERSION,
            "configured": settings_mod.is_configured(s),
            "papers": count,
        }
    )


# ---------------------------------------------------------------------------
# Provider model catalogues
# ---------------------------------------------------------------------------

@app.get("/api/providers/opencode-go/models")
def opencode_go_models():
    """Public OpenCode Go chat-model catalogue (cached; falls back offline)."""
    force = request.args.get("refresh") == "1"
    return jsonify(providers.get_opencode_go_models(force=force))


# ---------------------------------------------------------------------------
# Settings
# ---------------------------------------------------------------------------

@app.get("/api/settings")
def get_settings():
    return jsonify(settings_mod.public_settings())


@app.post("/api/settings")
def post_settings():
    data = json_body()
    try:
        public = settings_mod.save_settings(data)
    except ValueError as exc:
        return api_error(str(exc), 400)
    except OSError:
        return api_error("保存设置失败，请检查数据目录权限。", 500)
    return jsonify(public)


@app.post("/api/settings/test")
def test_settings():
    data = json_body()
    try:
        effective = settings_mod.test_payload(data)
    except ValueError as exc:
        return api_error(str(exc), 400)
    if not (effective.get("base_url") or "").strip() or not (effective.get("model") or "").strip():
        return api_error("请先填写 API Base URL 和模型名称。", 400)
    if not settings_mod.is_configured(effective):
        return api_error("请填写 API Key（本地 Ollama 等无需密钥的服务可留空）。", 400)
    messages = [
        {"role": "system", "content": "You are a connection test. Reply with exactly: OK"},
        {"role": "user", "content": "ping"},
    ]
    t0 = time.monotonic()
    try:
        llm.complete(messages, effective, temperature=0.0, max_tokens=24, stream=False)
    except llm.LLMError as exc:
        return api_error(exc.message, 502, "test_failed")
    latency = int((time.monotonic() - t0) * 1000)
    return jsonify(
        {
            "ok": True,
            "latency_ms": latency,
            "model": effective.get("model"),
            "reply": "OK",
        }
    )


# ---------------------------------------------------------------------------
# Papers
# ---------------------------------------------------------------------------

@app.get("/api/papers")
def list_papers():
    with dbm.db() as conn:
        rows = conn.execute("SELECT * FROM papers ORDER BY updated_at DESC").fetchall()
    items = []
    for row in rows:
        pid = row["id"]
        segments = dbm.get_segments(pid, include_hidden=False)
        stats = compute_stats(pid, segments)
        items.append(dbm.serialize_paper(row, stats))
    return jsonify({"papers": items})


@app.post("/api/papers")
def create_blank_paper():
    data = json_body()
    title = clamp_str(data.get("title"), 300) or "未命名论文"
    authors = clamp_str(data.get("authors"), 300)
    venue = clamp_str(data.get("venue"), 200)
    status = data.get("status") if data.get("status") in dbm.PAPER_STATUSES else "draft"
    notes = clamp_str(data.get("notes"), 5000)
    blocks = [
        {"kind": "title", "text": title, "en": title, "zh": "", "level": 0, "meta": {"source": "blank"}},
        {"kind": "paragraph", "text": "", "en": "", "zh": "", "level": 0, "meta": {}},
    ]
    pid = dbm.create_paper(
        title=title, authors=authors, venue=venue, status=status, source_format="blank",
        source_filename="", source_path="", notes=notes,
        meta={"preamble": "", "warnings": []}, blocks=blocks, glossary=[],
    )
    payload = paper_payload(pid, include_segments=False)
    return jsonify(payload), 201


@app.post("/api/papers/clip")
def create_clip():
    """Import a reviewed bilingual excerpt without calling any model."""
    data = json_body()
    for key in ("title", "en", "zh"):
        value = data.get(key, "")
        if not isinstance(value, str) or len(value) > (200 if key == "title" else 60000) or "\x00" in value:
            return api_error("摘录格式无效或过长。", 400)
    en, zh = (data.get(side, "").strip() for side in ("en", "zh"))
    if not (en or zh):
        return api_error("至少需要填写一侧正文。", 400)
    title = data.get("title", "").strip() or "双语摘录"
    is_zh = bool(re.search(r"[\u4e00-\u9fff]", title))
    blocks = [{"kind": "title", "en": "" if is_zh else title, "zh": title if is_zh else "",
               "sync_state": "zh_to_en" if is_zh else "untranslated", "sync_target": "en" if is_zh else "zh"}]
    left, right = (re.split(r"\n\s*\n", text) if text else [] for text in (en, zh))
    # Different paragraph counts have ambiguous correspondence. Keep the pair intact.
    if (en and zh and len(left) != len(right)) or max(len(left), len(right)) > 200:
        left, right = [en], [zh]
    for i in range(max(len(left), len(right))):
        a = left[i] if left else ""
        b = right[i] if right else ""
        block = {"kind": "paragraph", "en": a, "zh": b}
        if not a:
            block.update(sync_state="zh_to_en", sync_target="en")
        blocks.append(block)
    pid = dbm.create_paper(title=title, status="draft", blocks=blocks, meta={"source": "clip"})
    return jsonify(paper_id=pid), 201


@app.post("/api/papers/import")
def import_paper():
    if "file" not in request.files:
        return api_error("请选择要导入的文件。", 400)
    f = request.files["file"]
    filename = Path(f.filename or "").name
    if not filename:
        return api_error("请选择要导入的文件。", 400)
    ext = Path(filename).suffix.lower()
    if ext not in parsers.ALLOWED_EXTENSIONS:
        return api_error("不支持的文件类型。请上传 PDF、DOCX、LaTeX (.tex)、Markdown (.md) 或 TXT。", 400)
    data = f.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        return api_error("文件超过 40 MB 限制。", 413)
    try:
        parsed = parsers.parse_document(filename, data)
    except parsers.ParseError as exc:
        return api_error(str(exc), 400, "parse_failed")
    except Exception as exc:
        traceback.print_exc()
        return api_error("解析文档时出现意外错误：%s" % str(exc)[:160], 400, "parse_failed")

    title_override = clamp_str(request.form.get("title"), 300)
    title = title_override or (parsed.title or "").strip() or Path(filename).stem
    auto = (request.form.get("auto_translate") or "").strip().lower() in ("1", "true", "yes", "on")
    status = request.form.get("status") if request.form.get("status") in dbm.PAPER_STATUSES else "polishing"

    pid = dbm.new_id()
    folder = DATA_DIR / "uploads" / pid
    folder.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^A-Za-z0-9._\-\u4e00-\u9fff]+", "_", filename)[:120] or ("source" + ext)
    source_path = "uploads/%s/%s" % (pid, safe_name)
    try:
        (DATA_DIR / source_path).write_bytes(data)
        for asset in (getattr(parsed, "assets", None) or []):
            rel = str(asset.get("path") or "").replace("\\", "/").lstrip("/")
            if not rel or ".." in rel.split("/"):
                continue
            dest = folder / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(asset.get("data") or b"")
    except Exception as exc:
        shutil.rmtree(folder, ignore_errors=True)
        return api_error("保存上传文件失败：%s" % str(exc)[:120], 500)

    meta = dict(parsed.meta or {})
    meta["warnings"] = list(parsed.warnings or [])
    fmt = parsers.format_from_filename(filename)
    try:
        dbm.create_paper(
            paper_id=pid, title=title[:300], authors=(parsed.authors or "")[:300],
            venue=(parsed.venue or "")[:200], status=status, source_format=fmt,
            source_filename=filename[:200], source_path=source_path, notes="",
            meta=meta, blocks=parsed.blocks, glossary=[],
        )
    except Exception as exc:
        traceback.print_exc()
        shutil.rmtree(folder, ignore_errors=True)
        return api_error("创建论文记录失败：%s" % str(exc)[:160], 500)

    job = None
    if auto and settings_mod.is_configured(settings_mod.load_settings()):
        job = coordinator.start_batch(pid)
    payload = paper_payload(pid, include_segments=True)
    if payload is None:
        return api_error("导入后未能读取论文。", 500)
    if job is not None:
        payload["job"] = job
    return jsonify(payload), 201


@app.get("/api/papers/<paper_id>")
def get_paper(paper_id: str):
    payload = paper_payload(paper_id, include_segments=True)
    if payload is None:
        return api_error("论文不存在或已被删除。", 404)
    return jsonify(payload)


@app.patch("/api/papers/<paper_id>")
def patch_paper(paper_id: str):
    data = json_body()
    row = dbm.get_paper_row(paper_id)
    if not row:
        return api_error("论文不存在或已被删除。", 404)
    old_title = row["title"]
    fields: dict[str, str] = {}
    if "title" in data:
        fields["title"] = clamp_str(data.get("title"), 300) or "未命名论文"
    if "authors" in data:
        fields["authors"] = clamp_str(data.get("authors"), 300)
    if "venue" in data:
        fields["venue"] = clamp_str(data.get("venue"), 200)
    if "status" in data:
        st = str(data.get("status") or "")
        if st not in dbm.PAPER_STATUSES:
            return api_error("无效的论文状态。", 400)
        fields["status"] = st
    if "notes" in data:
        fields["notes"] = clamp_str(data.get("notes"), 5000)
    now = dbm.utcnow()
    title_seg_id = None
    with dbm.db() as conn:
        cur = conn.execute("SELECT * FROM papers WHERE id=?", (paper_id,)).fetchone()
        if not cur:
            return api_error("论文不存在或已被删除。", 404)
        sets = ["updated_at=?"]
        params: list = [now]
        for k, v in fields.items():
            sets.append("%s=?" % k)
            params.append(v)
        params.append(paper_id)
        conn.execute("UPDATE papers SET " + ", ".join(sets) + " WHERE id=?", params)
        new_title = fields.get("title", old_title)
        if "title" in fields and new_title.strip() != old_title.strip():
            trow = conn.execute(
                "SELECT * FROM segments WHERE paper_id=? AND kind='title' ORDER BY seq LIMIT 1", (paper_id,)
            ).fetchone()
            if trow is not None:
                te = (trow["en"] or "").strip()
                tz = (trow["zh"] or "").strip()
                if not te or te == old_title.strip() or tz == old_title.strip() or te == (trow["en_source"] or "").strip():
                    new_state = "en_to_zh" if tz else "untranslated"
                    conn.execute(
                        "UPDATE segments SET en=?, sync_state=?, sync_target='zh', error=NULL, warn=NULL,"
                        " rev=rev+1, updated_at=? WHERE id=?",
                        (new_title, new_state, now, trow["id"]),
                    )
                    if (trow["en"] or "") != new_title:
                        dbm.add_revision(conn, paper_id, trow["id"], "en", "manual", trow["en"] or "", new_title, {"source": "metadata"})
                    title_seg_id = trow["id"]
    if title_seg_id:
        fresh_seg = dbm.get_segment(title_seg_id)
        if fresh_seg:
            publish(paper_id, {"type": "segment", "segment": fresh_seg})
            coordinator.schedule_sync(title_seg_id)
    payload = paper_payload(paper_id, include_segments=False)
    if title_seg_id:
        payload["title_segment"] = dbm.get_segment(title_seg_id)
    return jsonify(payload)


@app.delete("/api/papers/<paper_id>")
def delete_paper(paper_id: str):
    row = dbm.get_paper_row(paper_id)
    if not row:
        return api_error("论文不存在或已被删除。", 404)
    coordinator.cancel_paper(paper_id)
    with dbm.db() as conn:
        conn.execute("DELETE FROM papers WHERE id=?", (paper_id,))
    shutil.rmtree(DATA_DIR / "uploads" / paper_id, ignore_errors=True)
    return jsonify({"ok": True})


@app.post("/api/papers/<paper_id>/duplicate")
def duplicate_paper(paper_id: str):
    row = dbm.get_paper_row(paper_id)
    if not row:
        return api_error("论文不存在或已被删除。", 404)
    segs = dbm.get_segments(paper_id, include_hidden=True)
    meta = dbm.get_paper_meta(row)
    glossary = dbm.get_glossary(paper_id)
    blocks = []
    for s in segs:
        kind = s["kind"]
        if kind == "locked":
            blocks.append(
                {
                    "kind": "locked", "text": s["en"] or "", "en": s["en"] or "", "zh": "",
                    "level": s.get("level", 0), "tex_cmd": s.get("tex_cmd", ""), "tex_opt": s.get("tex_opt", ""),
                    "meta": s.get("meta") or {}, "en_source": s["en"] or "",
                }
            )
            continue
        en = s.get("en") or ""
        zh = s.get("zh") or ""
        if (not en.strip()) and (not zh.strip()):
            st, target = "synced", None
        elif not zh.strip():
            st, target = "untranslated", "zh"
        elif not en.strip():
            st, target = "zh_to_en", "en"
        else:
            st, target = "synced", None
        blocks.append(
            {
                "kind": kind, "text": en, "en": en, "zh": zh, "en_source": s.get("en_source") or en,
                "zh_source": s.get("zh_source") or (zh if zh.strip() else ""), "level": s.get("level", 0),
                "section": s.get("section", ""), "tex_cmd": s.get("tex_cmd", ""), "tex_opt": s.get("tex_opt", ""),
                "meta": s.get("meta") or {}, "sync_state": st, "sync_target": target,
            }
        )
    new_id_ = dbm.create_paper(
        title=(row["title"] + "（副本）")[:300], authors=row["authors"], venue=row["venue"], status=row["status"],
        source_format=row["source_format"], source_filename=row["source_filename"], source_path="", notes=row["notes"],
        meta=meta, blocks=blocks,
        glossary=[{"en": g["en"], "zh": g["zh"], "note": g["note"]} for g in glossary],
    )
    try:
        src_folder = DATA_DIR / "uploads" / paper_id
        if src_folder.is_dir():
            shutil.copytree(src_folder, DATA_DIR / "uploads" / new_id_)
    except Exception:
        traceback.print_exc()
    payload = paper_payload(new_id_, include_segments=False)
    return jsonify(payload), 201


@app.route("/api/papers/<paper_id>/snapshots", methods=["GET", "POST"])
def paper_snapshots(paper_id):
    creating = request.method == "POST"
    if creating:
        name = json_body().get("name")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            return api_error("请填写 1 至 80 字的快照名称。", 400)
    with dbm.db() as conn:
        conn.execute("BEGIN IMMEDIATE" if creating else "BEGIN")
        current = snapshots.state(conn, paper_id)
        if current is None:
            return api_error("论文不存在。", 404)
        if creating:
            saved = snapshots.save(conn, paper_id, current, name.strip())
            return jsonify(snapshot=saved), 201
        return jsonify(snapshots=snapshots.listing(conn, paper_id), fingerprint=snapshots.fingerprint(current))


@app.get("/api/papers/<paper_id>/snapshots/<sid>/compare")
def compare_snapshot(paper_id, sid):
    against = request.args.get("against")
    with dbm.db() as conn:
        conn.execute("BEGIN")
        before = snapshots.read(conn, paper_id, sid)
        after = snapshots.read(conn, paper_id, against) if against else snapshots.state(conn, paper_id)
    if before is None or after is None:
        return api_error("快照或论文不存在，请重新选择。", 404)
    return jsonify(changes=snapshots.compare(before, after),
                   fingerprint=None if against else snapshots.fingerprint(after))


@app.post("/api/papers/<paper_id>/snapshots/<sid>/restore-segments")
def restore_selected_segments(paper_id, sid):
    data = json_body()
    ids = data.get("ids")
    if (not isinstance(ids, list) or not ids or not all(isinstance(i, str) for i in ids)
            or len(ids) != len(set(ids))):
        return api_error("请勾选需要恢复的段落，不能重复选择。")
    with coordinator.lock, dbm.db() as conn:
        if coordinator.active_job(paper_id):
            return api_error("请先停止批量翻译，再恢复所选段落。", 409, "job_active")
        conn.execute("BEGIN IMMEDIATE")
        target = snapshots.read(conn, paper_id, sid)
        if target is None:
            return api_error("快照不存在或已删除。", 404)
        current = snapshots.state(conn, paper_id)
        if data.get("fingerprint") != snapshots.fingerprint(current):
            return api_error("稿件已改变，请刷新对比并重新选择。", 409, "snapshot_conflict")
        eligible = snapshots.restorable(target, current)
        if not eligible.issuperset(ids):
            return api_error("只能恢复两个版本中都存在且正文有变化的可编辑段落。", 400)
        backup = snapshots.restore_selected(conn, paper_id, current, target, sid, set(ids))
        for seg_id in ids:
            coordinator.cancel_segment(seg_id)
    publish(paper_id, {"type": "paper_restored", "restore_id": backup["id"]})
    return jsonify(backup=backup, count=len(ids))


@app.delete("/api/papers/<paper_id>/snapshots/<sid>")
def delete_snapshot(paper_id, sid):
    with dbm.db() as conn:
        cur = conn.execute("DELETE FROM snapshots WHERE paper_id=? AND id=?", (paper_id, sid))
        if not cur.rowcount:
            return api_error("快照不存在或已删除。", 404)
    return jsonify(ok=True)


@app.post("/api/papers/<paper_id>/snapshots/<sid>/restore")
def restore_snapshot(paper_id, sid):
    fingerprint = json_body().get("fingerprint")
    with coordinator.lock, dbm.db() as conn:
        if coordinator.active_job(paper_id):
            return api_error("请先停止批量翻译，待任务结束后再回滚。", 409, "job_active")
        conn.execute("BEGIN IMMEDIATE")
        target = snapshots.read(conn, paper_id, sid)
        if target is None:
            return api_error("快照不存在或已删除。", 404)
        current = snapshots.state(conn, paper_id)
        if fingerprint != snapshots.fingerprint(current):
            return api_error("稿件在确认期间有变化，请刷新快照列表后重新确认。", 409, "snapshot_conflict")
        backup = snapshots.restore(conn, paper_id, current, target)
        for seg in current["segments"]:
            coordinator.cancel_segment(seg["id"])
    publish(paper_id, {"type": "paper_restored", "restore_id": backup["id"]})
    return jsonify(ok=True, backup=backup)


# ---------------------------------------------------------------------------
# Segments / synchronous save / explicit sync
# ---------------------------------------------------------------------------

def _apply_segment_patch(seg_id: str, side: str, value: str, restore_id=None) -> dict:
    seg = dbm.get_segment(seg_id)
    if seg is None:
        raise ConflictError("段落不存在或所属论文已被删除。")
    if seg["kind"] == "locked" or (seg.get("meta") or {}).get("hidden"):
        raise ConflictError("此内容已锁定保护，不参与编辑与翻译。")
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    if len(value) > 200000:
        raise ConflictError("段落内容过长（超过 200000 字符）。")
    paper_id = seg["paper_id"]
    now = dbm.utcnow()
    target = "en" if side == "zh" else "zh"
    new_state = "zh_to_en" if side == "zh" else "en_to_zh"
    with coordinator.lock, dbm.db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM segments WHERE id=?", (seg_id,)).fetchone()
        if row is None:
            raise ConflictError("段落不存在或所属论文已被删除。")
        if restore_id is not None:
            paper = conn.execute("SELECT meta FROM papers WHERE id=?", (paper_id,)).fetchone()
            if dbm._loads(paper["meta"], {}).get("restore_id", "") != restore_id:
                raise ConflictError("论文已回滚，请复制未保存的文字后刷新。")
        old = row[side] or ""
        if value == old:
            return {"segment": dbm.serialize_segment(row), "changed": False}
        coordinator.cancel_segment(seg_id)
        cur = conn.execute(
            "UPDATE segments SET %s=?, sync_state=?, sync_target=?, error=NULL, warn=NULL, rev=rev+1, updated_at=?"
            " WHERE id=? AND rev=?" % side,
            (value, new_state, target, now, seg_id, row["rev"]),
        )
        if cur.rowcount == 0:
            raise ConflictError("段落刚刚被其他操作更新，请重试。")
        dbm.add_revision(conn, paper_id, seg_id, side, "manual", old, value, {})
        if row["kind"] == "title":
            new_en = value if side == "en" else (row["en"] or "")
            new_zh = value if side == "zh" else (row["zh"] or "")
            prow = conn.execute("SELECT title FROM papers WHERE id=?", (paper_id,)).fetchone()
            _refresh_title_paper(conn, paper_id, now, new_en, new_zh, prow["title"] if prow else "")
        else:
            conn.execute("UPDATE papers SET updated_at=? WHERE id=?", (now, paper_id))
    fresh = dbm.get_segment(seg_id)
    publish(paper_id, {"type": "segment", "segment": fresh})
    scheduled = coordinator.schedule_sync(seg_id)
    return {"segment": fresh, "changed": True, "scheduled": scheduled}


@app.patch("/api/segments/<seg_id>")
def patch_segment(seg_id: str):
    data = json_body()
    side = data.get("side")
    value = data.get("value")
    if side not in ("en", "zh"):
        return api_error("无效的编辑侧。", 400)
    if not isinstance(value, str):
        return api_error("缺少段落内容。", 400)
    try:
        result = _apply_segment_patch(seg_id, side, value, data.get("restore_id"))
    except ConflictError as exc:
        return api_error(str(exc), 409)
    return jsonify(result)


@app.get("/api/segments/<seg_id>")
def get_one_segment(seg_id: str):
    seg = dbm.get_segment(seg_id)
    if seg is None:
        return api_error("段落不存在。", 404)
    return jsonify({"segment": seg})


@app.post("/api/segments/<seg_id>/sync")
def sync_segment(seg_id: str):
    data = json_body()
    side = data.get("side")
    if side is not None and side not in ("en", "zh"):
        return api_error("无效的同步方向。", 400)
    seg = dbm.get_segment(seg_id)
    if seg is None:
        return api_error("段落不存在。", 404)
    if seg["kind"] == "locked":
        return api_error("锁定内容不参与翻译。", 409)
    if not settings_mod.is_configured(settings_mod.load_settings()):
        return api_error("尚未配置模型 API。请先在「设置」中填写 API Key。", 400, "not_configured")
    try:
        coordinator.sync_now(seg_id, side)
    except ConflictError as exc:
        return api_error(str(exc), 409)
    return jsonify({"ok": True, "segment": dbm.get_segment(seg_id)})


@app.put("/api/segments/<seg_id>/note")
def update_segment_note(seg_id: str):
    """One private review note per visible block, independent of translation revisions."""
    data = json_body()
    text = data.get("text")
    resolved = data.get("resolved", False)
    version = data.get("version")
    if not isinstance(text, str) or len(text) > 2000 or not isinstance(resolved, bool):
        return api_error("批注需为 2000 字以内的文本。", 400)
    if type(version) is not int or version < 0:
        return api_error("缺少有效的批注版本。", 400)
    text = text.strip()
    with dbm.db() as conn:
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT paper_id, meta FROM segments WHERE id=?", (seg_id,)).fetchone()
        if row is None:
            return api_error("段落不存在。", 404)
        meta = dbm._loads(row["meta"], {})
        if meta.get("hidden"):
            return api_error("隐藏结构块无法添加批注。", 409)
        if version != meta.get("note_version", 0):
            return api_error("批注已在其他窗口修改，请重新打开后再编辑。", 409, "note_conflict")
        meta["note_version"] = version + 1
        if text:
            meta["review_note"] = {"text": text, "resolved": resolved}
        else:
            meta.pop("review_note", None)
        conn.execute("UPDATE segments SET meta=? WHERE id=?", (json.dumps(meta, ensure_ascii=False), seg_id))
        conn.execute("UPDATE papers SET updated_at=? WHERE id=?", (dbm.utcnow(), row["paper_id"]))
    event = {"type": "note", "segment_id": seg_id, "version": version + 1, "note": meta.get("review_note")}
    publish(row["paper_id"], event)
    return jsonify(event)


@app.post("/api/segments/<seg_id>/rewrite/preview")
@app.post("/api/segments/<seg_id>/rewrite")
def rewrite_segment(seg_id: str):
    data = json_body()
    side = data.get("side")
    action = data.get("action") or "custom"
    intensity = data.get("intensity") or "standard"
    instruction = data.get("instruction") or ""
    if side not in ("en", "zh"):
        return api_error("无效的改写侧。", 400)
    if action not in ("humanize", "academic", "concise", "fluent", "logic", "custom"):
        return api_error("不支持的润色操作。", 400)
    if not isinstance(instruction, str):
        instruction = ""
    seg0 = dbm.get_segment(seg_id)
    if seg0 is None:
        return api_error("段落不存在。", 404)
    if seg0["kind"] == "locked" or (seg0.get("meta") or {}).get("hidden"):
        return api_error("锁定内容不参与改写。", 409)
    if not (seg0.get(side) or "").strip():
        return api_error("当前所选一侧没有内容，无法重写。", 400)
    if action == "custom" and not instruction.strip():
        return api_error("请填写自定义改写要求。", 400)
    s = settings_mod.load_settings()
    if not settings_mod.is_configured(s):
        return api_error("尚未配置模型 API。请先在「设置」中填写 API Key。", 400, "not_configured")
    base_rev = data.get("base_rev")
    try:
        base_rev = int(base_rev) if base_rev is not None else seg0["rev"]
    except (TypeError, ValueError):
        base_rev = seg0["rev"]
    if base_rev != seg0["rev"]:
        return api_error("段落内容已更新，请稍后重试。", 409, "rev_conflict")

    paper_id = seg0["paper_id"]
    preview = request.path.endswith("/preview")
    if not preview:
        coordinator.cancel_segment(seg_id)
    paper = dbm.get_paper_row(paper_id)
    segments = dbm.get_segments(paper_id, include_hidden=False)
    glossary = dbm.get_glossary(paper_id)

    def restore_after_failure():
        """If we cancelled an in-flight sync, put it back into a clean pending state."""
        if preview:
            return
        changed = False
        with dbm.db() as conn:
            row = conn.execute("SELECT * FROM segments WHERE id=?", (seg_id,)).fetchone()
            if row is not None and row["rev"] == seg0["rev"] and row["sync_state"] == "translating":
                target = row["sync_target"] or "zh"
                pending = "zh_to_en" if target == "en" else "en_to_zh"
                conn.execute(
                    "UPDATE segments SET sync_state=?, error=NULL, updated_at=? WHERE id=? AND rev=?",
                    (pending, dbm.utcnow(), seg_id, row["rev"]),
                )
                changed = True
        if changed:
            fresh = dbm.get_segment(seg_id)
            if fresh:
                publish(paper_id, {"type": "segment", "segment": fresh})
        coordinator.schedule_sync(seg_id)

    try:
        result = engine.rewrite_segment(
            seg0, side, action, segments, paper, glossary, s,
            intensity=intensity, instruction=instruction,
        )
    except llm.LLMError as exc:
        restore_after_failure()
        return api_error(exc.message, 502, "rewrite_failed")
    except engine.EngineError as exc:
        restore_after_failure()
        return api_error(str(exc), 400, "rewrite_failed")
    except Exception as exc:
        traceback.print_exc()
        restore_after_failure()
        return api_error("改写时发生内部错误：%s" % str(exc)[:160], 500, "rewrite_failed")

    new_text = result["text"]
    old_text = seg0.get(side) or ""
    if new_text.strip() == old_text.strip():
        fresh = dbm.get_segment(seg_id)
        if fresh is None:
            return api_error("段落不存在。", 404)
        restore_after_failure()
        return jsonify({"segment": dbm.get_segment(seg_id), "unchanged": True, "message": "内容没有产生变化。", "action": action})

    meta = {
        "label": result.get("label") or engine.REWRITE_ACTION_LABELS.get(action, action),
        "polish_action": action,
        "model": s.get("model"),
        "provider": s.get("provider"),
    }
    if action == "humanize":
        meta["intensity"] = intensity if intensity in engine.HUMANIZE_INTENSITY else "standard"
    if action == "custom":
        meta["instruction"] = instruction.strip()[:200]
    if preview:
        ticket = _suggestions.dumps({
            "id": seg_id, "rev": base_rev, "side": side, "text": new_text, "meta": meta,
        })
        return jsonify({
            "preview": True, "ticket": ticket, "before": old_text, "after": new_text,
            "groups": sentence_review.groups(old_text, new_text),
            "label": meta["label"], "numbers_changed": qa.extract_numbers(old_text) != qa.extract_numbers(new_text),
        })
    return _commit_rewrite(seg_id, base_rev, side, new_text, meta)


@app.post("/api/segments/<seg_id>/rewrite/accept")
def accept_rewrite(seg_id: str):
    data = json_body()
    ticket = data.get("ticket")
    if not isinstance(ticket, str) or not ticket:
        return api_error("缺少改写建议。", 400)
    try:
        proposal = _suggestions.loads(ticket, max_age=3600)
    except BadData:
        return api_error("建议已失效，请重新生成。", 400, "invalid_suggestion")
    if proposal["id"] != seg_id:
        return api_error("建议与段落不匹配。", 409, "rev_conflict")
    if "selected" in data:
        seg = dbm.get_segment(seg_id)
        if not seg or seg["rev"] != proposal["rev"]:
            return api_error("段落已更新，请重新生成建议。", 409, "rev_conflict")
        try:
            text, count = sentence_review.select(seg[proposal["side"]], proposal["text"], data["selected"])
        except ValueError as exc:
            return api_error(str(exc), 400, "invalid_selection")
        proposal["text"] = text
        proposal["meta"].update(selected=data["selected"], suggestion_count=count)
    return _commit_rewrite(seg_id, proposal["rev"], proposal["side"], proposal["text"], proposal["meta"])


def _commit_rewrite(seg_id: str, base_rev: int, side: str, new_text: str, meta: dict):
    action = meta["polish_action"]
    now = dbm.utcnow()
    target = "en" if side == "zh" else "zh"
    new_state = "zh_to_en" if side == "zh" else "en_to_zh"
    with dbm.db() as conn:
        # Serialise acceptance with edits, translations and double clicks.
        conn.execute("BEGIN IMMEDIATE")
        row = conn.execute("SELECT * FROM segments WHERE id=?", (seg_id,)).fetchone()
        if row is None:
            return api_error("段落不存在。", 404)
        if row["rev"] != base_rev:
            return api_error("段落已更新，请重新生成建议。当前稿件已保留。", 409, "rev_conflict")
        paper_id = row["paper_id"]
        old_text = row[side] or ""
        cur = conn.execute(
            "UPDATE segments SET %s=?, sync_state=?, sync_target=?, error=NULL, warn=NULL, rev=rev+1, updated_at=?"
            " WHERE id=? AND rev=?" % side,
            (new_text, new_state, target, now, seg_id, base_rev),
        )
        if cur.rowcount == 0:
            return api_error("段落刚刚被更新，请重试。", 409, "rev_conflict")
        rev_action = "humanize" if action == "humanize" else "polish"
        dbm.add_revision(conn, paper_id, seg_id, side, rev_action, old_text, new_text, meta)
        if row["kind"] == "title":
            new_en = new_text if side == "en" else (row["en"] or "")
            new_zh = new_text if side == "zh" else (row["zh"] or "")
            prow = conn.execute("SELECT title FROM papers WHERE id=?", (paper_id,)).fetchone()
            _refresh_title_paper(conn, paper_id, now, new_en, new_zh, prow["title"] if prow else "")
        else:
            conn.execute("UPDATE papers SET updated_at=? WHERE id=?", (now, paper_id))
    fresh = dbm.get_segment(seg_id)
    if fresh is None:
        return api_error("改写结果未能保存，请重试。", 500)
    publish(paper_id, {"type": "segment", "segment": fresh})
    scheduled = coordinator.schedule_sync(seg_id, delay_ms=60)
    return jsonify(
        {
            "segment": fresh,
            "unchanged": False,
            "action": action,
            "label": meta["label"],
            "scheduled": scheduled,
        }
    )


@app.post("/api/papers/<paper_id>/segments")
def add_segment(paper_id: str):
    """Append an empty paragraph, or insert it right after ``after_seq``.

    Inserting shifts the sequence numbers of later segments (including hidden
    LaTeX structure tokens) and returns ``seq_updates`` so open clients can
    refresh their ordering without a full reload.
    """
    if not dbm.get_paper_row(paper_id):
        return api_error("论文不存在或已被删除。", 404)
    data = json_body()
    after_seq = data.get("after_seq")
    anchor = None
    if after_seq is not None:
        if isinstance(after_seq, bool):
            return api_error("after_seq 必须是整数。", 400)
        try:
            after_seq = int(after_seq)
        except (TypeError, ValueError):
            return api_error("after_seq 必须是整数。", 400)
    now = dbm.utcnow()
    seg_id = dbm.new_id()
    updates: list[dict] = []
    with dbm.db() as conn:
        if after_seq is not None:
            anchor = conn.execute(
                "SELECT * FROM segments WHERE paper_id=? AND seq=?", (paper_id, after_seq)
            ).fetchone()
            if anchor is None:
                return api_error("找不到要插入位置的锚点段落。", 404)
            seq = after_seq + 1
            shifted = conn.execute(
                "SELECT id, seq FROM segments WHERE paper_id=? AND seq > ? ORDER BY seq", (paper_id, after_seq)
            ).fetchall()
            updates = [{"id": r["id"], "seq": int(r["seq"]) + 1} for r in shifted]
            if shifted:
                conn.execute("UPDATE segments SET seq = seq + 1 WHERE paper_id=? AND seq > ?", (paper_id, after_seq))
            section = anchor["section"] or ""
        else:
            row = conn.execute("SELECT COALESCE(MAX(seq), -1) AS m FROM segments WHERE paper_id=?", (paper_id,)).fetchone()
            seq = int(row["m"]) + 1
            section = ""
        conn.execute(
            "INSERT INTO segments(id, paper_id, seq, kind, level, section, en, zh, en_source, zh_source,"
            " sync_state, sync_target, error, warn, rev, tex_cmd, tex_opt, meta, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (seg_id, paper_id, seq, "paragraph", 0, section, "", "", "", "", "synced", None, None, None, 1, "", "", "{}", now, now),
        )
        conn.execute("UPDATE papers SET updated_at=? WHERE id=?", (now, paper_id))
    seg = dbm.get_segment(seg_id)
    if updates:
        publish(paper_id, {"type": "seq_shift", "updates": updates})
    publish(paper_id, {"type": "segment", "segment": seg})
    return jsonify({"segment": seg, "seq_updates": updates}), 201


# ---------------------------------------------------------------------------
# Batch translation jobs
# ---------------------------------------------------------------------------

@app.post("/api/papers/<paper_id>/translate")
def translate_paper(paper_id: str):
    if not dbm.get_paper_row(paper_id):
        return api_error("论文不存在或已被删除。", 404)
    if not settings_mod.is_configured(settings_mod.load_settings()):
        return api_error("尚未配置模型 API。请先在「设置」中填写 API Key 与模型。", 400, "not_configured")
    with coordinator.lock:
        existing = coordinator.active_job(paper_id)
        if existing:
            return jsonify({"job": existing, "already_running": True})
        job = coordinator.start_batch(paper_id)
    if job is None:
        return jsonify({"job": None, "message": "全部段落已同步，无需翻译。"})
    return jsonify({"job": job}), 202


@app.get("/api/jobs/<job_id>")
def get_job(job_id: str):
    job = coordinator.get_job(job_id)
    if not job:
        return api_error("任务不存在或已结束。", 404)
    return jsonify({"job": job})


@app.post("/api/jobs/<job_id>/cancel")
def cancel_job(job_id: str):
    job = coordinator.cancel_job(job_id)
    if not job:
        return api_error("任务不存在或已结束。", 404)
    return jsonify({"job": job})


# ---------------------------------------------------------------------------
# Glossary
# ---------------------------------------------------------------------------

@app.post("/api/papers/<paper_id>/glossary")
def add_glossary(paper_id: str):
    if not dbm.get_paper_row(paper_id):
        return api_error("论文不存在或已被删除。", 404)
    data = json_body()
    en = re.sub(r"\s+", " ", str(data.get("en") or "")).strip()[:120]
    zh = re.sub(r"\s+", " ", str(data.get("zh") or "")).strip()[:120]
    note = re.sub(r"\s+", " ", str(data.get("note") or "")).strip()[:240]
    if not en or not zh:
        return api_error("请同时填写英文术语与中文译名。", 400)
    now = dbm.utcnow()
    with dbm.db() as conn:
        existing = conn.execute(
            "SELECT id FROM glossary WHERE paper_id=? AND lower(en)=lower(?)", (paper_id, en)
        ).fetchone()
        if existing:
            conn.execute("UPDATE glossary SET en=?, zh=?, note=? WHERE id=?", (en, zh, note, existing["id"]))
        else:
            conn.execute(
                "INSERT INTO glossary(paper_id, en, zh, note, created_at) VALUES (?,?,?,?,?)",
                (paper_id, en, zh, note, now),
            )
    return jsonify({"glossary": dbm.get_glossary(paper_id)}), 201


@app.delete("/api/glossary/<int:gid>")
def delete_glossary(gid: int):
    with dbm.db() as conn:
        row = conn.execute("SELECT * FROM glossary WHERE id=?", (gid,)).fetchone()
        if row is None:
            return api_error("术语不存在。", 404)
        paper_id = row["paper_id"]
        conn.execute("DELETE FROM glossary WHERE id=?", (gid,))
    return jsonify({"glossary": dbm.get_glossary(paper_id)})


def _csv_safe_part(value: str) -> str:
    safe = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", value or "paper")
    safe = re.sub(r"\s+", " ", safe).strip().strip(".")[:64]
    return safe or "paper"


@app.get("/api/papers/<paper_id>/glossary/export")
def export_glossary(paper_id: str):
    row = dbm.get_paper_row(paper_id)
    if not row:
        return api_error("论文不存在或已被删除。", 404)
    terms = dbm.get_glossary(paper_id)
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(["en", "zh", "note"])
    for t in terms:
        writer.writerow([t.get("en") or "", t.get("zh") or "", t.get("note") or ""])
    data = ("\ufeff" + buf.getvalue()).encode("utf-8")
    filename = _csv_safe_part(row["title"]) + "_glossary.csv"
    resp = Response(data, mimetype="text/csv")
    resp.headers["Content-Disposition"] = (
        'attachment; filename="paperweave-glossary.csv"; filename*=UTF-8\'\'%s' % quote(filename)
    )
    resp.headers["Content-Length"] = str(len(data))
    return resp


def _glossary_csv_header(row: list[str]) -> bool:
    if len(row) < 2:
        return False
    a = re.sub(r"\s+", " ", (row[0] or "")).strip().lower()
    b = re.sub(r"\s+", " ", (row[1] or "")).strip().lower()
    first = {"en", "english", "term", "source", "source term", "英文", "英文术语"}
    second = {"zh", "cn", "chinese", "translation", "target", "target term", "中文", "中文译名", "译名"}
    return a in first and b in second


@app.post("/api/papers/<paper_id>/glossary/import")
def import_glossary(paper_id: str):
    """Import/update terms from CSV / TSV (UTF-8 with or without BOM, or GB18030)."""
    if not dbm.get_paper_row(paper_id):
        return api_error("论文不存在或已被删除。", 404)
    text = None
    if "file" in request.files:
        f = request.files["file"]
        if not f or not f.filename:
            return api_error("请选择要导入的术语 CSV 文件。", 400)
        raw = f.read(1024 * 1024 + 1)
        if len(raw) > 1024 * 1024:
            return api_error("术语文件超过 1 MB 限制。", 413)
        if not raw.strip():
            return api_error("术语文件是空的。", 400)
        for enc in ("utf-8-sig", "gb18030"):
            try:
                text = raw.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            return api_error("无法识别文件编码，请另存为 UTF-8 或 GB18030 的 CSV。", 400)
    else:
        data = json_body()
        if isinstance(data.get("text"), str) and data["text"].strip():
            text = data["text"]
    if text is None or not text.strip():
        return api_error("没有可导入的术语内容。", 400)

    sample = text[:4096]
    delimiter = ","
    try:
        delimiter = csv.Sniffer().sniff(sample, delimiters=",\t;").delimiter
    except csv.Error:
        delimiter = "\t" if sample.count("\t") > sample.count(",") else ","
    try:
        rows = list(csv.reader(io.StringIO(text), delimiter=delimiter))
    except csv.Error as exc:
        return api_error("CSV 解析失败：%s" % str(exc)[:120], 400)

    def clean(v) -> str:
        return re.sub(r"\s+", " ", str(v or "")).strip()

    parsed: list[tuple[str, str, str]] = []
    skipped = 0
    seen_header = False
    for row in rows:
        if not row or not any((c or "").strip() for c in row):
            continue
        if not seen_header:
            seen_header = True
            if _glossary_csv_header(row):
                continue
        if len(row) < 2:
            skipped += 1
            continue
        en = clean(row[0])[:120]
        zh = clean(row[1])[:120]
        note = clean(row[2])[:240] if len(row) > 2 else ""
        if not en or not zh:
            skipped += 1
            continue
        if len(parsed) >= 500:
            skipped += 1
            continue
        parsed.append((en, zh, note))
    if not parsed and skipped == 0:
        return api_error("没有找到有效的术语行（需要至少两列：英文、中文）。", 400)

    added = updated = 0
    now = dbm.utcnow()
    with dbm.db() as conn:
        for en, zh, note in parsed:
            existing = conn.execute(
                "SELECT * FROM glossary WHERE paper_id=? AND lower(en)=lower(?)", (paper_id, en)
            ).fetchone()
            if existing:
                if existing["en"] != en or existing["zh"] != zh or existing["note"] != note:
                    conn.execute("UPDATE glossary SET en=?, zh=?, note=? WHERE id=?", (en, zh, note, existing["id"]))
                    updated += 1
            else:
                conn.execute(
                    "INSERT INTO glossary(paper_id, en, zh, note, created_at) VALUES (?,?,?,?,?)",
                    (paper_id, en, zh, note, now),
                )
                added += 1
    return jsonify({"added": added, "updated": updated, "skipped": skipped, "glossary": dbm.get_glossary(paper_id)})


@app.post("/api/papers/<paper_id>/glossary/extract")
def extract_glossary(paper_id: str):
    paper = dbm.get_paper_row(paper_id)
    if not paper:
        return api_error("论文不存在或已被删除。", 404)
    s = settings_mod.load_settings()
    if not settings_mod.is_configured(s):
        return api_error("尚未配置模型 API。请先在「设置」中填写 API Key。", 400, "not_configured")
    segments = dbm.get_segments(paper_id, include_hidden=False)
    text = engine.paper_text_for_extraction(segments)
    if not text.strip():
        return api_error("论文还没有可提取术语的内容。", 400)
    existing = dbm.get_glossary(paper_id)
    try:
        terms = engine.extract_glossary(text, paper["title"], existing, s)
    except llm.LLMError as exc:
        return api_error(exc.message, 502, "extract_failed")
    except engine.EngineError as exc:
        return api_error(str(exc), 502, "extract_failed")
    except Exception as exc:
        traceback.print_exc()
        return api_error("提取术语时发生内部错误：%s" % str(exc)[:160], 500)
    now = dbm.utcnow()
    added = []
    if terms:
        with dbm.db() as conn:
            for t in terms:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO glossary(paper_id, en, zh, note, created_at) VALUES (?,?,?,?,?)",
                    (paper_id, t["en"], t["zh"], t.get("note") or "", now),
                )
                if cur.rowcount:
                    added.append(t)
    return jsonify({"added": added, "glossary": dbm.get_glossary(paper_id)})


# ---------------------------------------------------------------------------
# Analysis / revisions / restore
# ---------------------------------------------------------------------------

@app.get("/api/papers/<paper_id>/analysis")
def paper_analysis(paper_id: str):
    if not dbm.get_paper_row(paper_id):
        return api_error("论文不存在或已被删除。", 404)
    segments = dbm.get_segments(paper_id, include_hidden=False)
    analysis = writing.analyze_document(segments)
    analysis["changes"] = writing.diff_vs_source(segments)
    return jsonify(analysis)


@app.get("/api/papers/<paper_id>/qa")
def paper_qa(paper_id: str):
    """Deterministic pre-submission QA: sync state, numbers, terms, protected spans."""
    if not dbm.get_paper_row(paper_id):
        return api_error("论文不存在或已被删除。", 404)
    # Include hidden LaTeX structural tokens (labels, refs, maketitle, etc.) so the
    # cross-reference checks can see the whole document structure.
    segments = dbm.get_segments(paper_id, include_hidden=True)
    glossary = dbm.get_glossary(paper_id)
    return jsonify(qa.qa_document(segments, glossary))


@app.get("/api/papers/<paper_id>/revisions")
def paper_revisions(paper_id: str):
    if not dbm.get_paper_row(paper_id):
        return api_error("论文不存在或已被删除。", 404)
    segment_id = request.args.get("segment_id") or ""
    try:
        limit = max(1, min(120, int(request.args.get("limit") or 40)))
    except ValueError:
        limit = 40
    with dbm.db() as conn:
        if segment_id:
            seg = conn.execute("SELECT id FROM segments WHERE id=? AND paper_id=?", (segment_id, paper_id)).fetchone()
            if not seg:
                return jsonify({"revisions": []})
            rows = conn.execute(
                "SELECT r.*, s.seq AS segment_seq, s.section AS segment_section, s.kind AS segment_kind, s.meta AS segment_meta"
                " FROM revisions r JOIN segments s ON s.id=r.segment_id"
                " WHERE r.paper_id=? AND r.segment_id=? ORDER BY r.id DESC LIMIT ?",
                (paper_id, segment_id, limit * 2),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT r.*, s.seq AS segment_seq, s.section AS segment_section, s.kind AS segment_kind, s.meta AS segment_meta"
                " FROM revisions r JOIN segments s ON s.id=r.segment_id"
                " WHERE r.paper_id=? ORDER BY r.id DESC LIMIT ?",
                (paper_id, limit * 2),
            ).fetchall()
    revisions = []
    for r in rows:
        seg_meta = dbm._loads(r["segment_meta"], {})
        if seg_meta.get("hidden"):
            continue
        rid = r["id"]
        rev = {
            "id": rid,
            "segment_id": r["segment_id"],
            "segment_seq": r["segment_seq"],
            "segment_section": r["segment_section"],
            "segment_kind": r["segment_kind"],
            "side": r["side"],
            "action": r["action"],
            "prev": r["prev"],
            "next": r["next"],
            "meta": dbm._loads(r["meta"], {}),
            "created_at": r["created_at"],
        }
        revisions.append(rev)
        if len(revisions) >= limit:
            break
    return jsonify({"revisions": revisions})


@app.post("/api/revisions/<int:rev_id>/restore")
def restore_revision(rev_id: int):
    with dbm.db() as conn:
        rev = conn.execute("SELECT * FROM revisions WHERE id=?", (rev_id,)).fetchone()
    if rev is None:
        return api_error("修订记录不存在。", 404)
    seg = dbm.get_segment(rev["segment_id"])
    if seg is None:
        return api_error("对应段落已不存在。", 404)
    if seg["kind"] == "locked":
        return api_error("锁定内容不支持恢复。", 409)
    side = rev["side"]
    if side not in ("en", "zh"):
        return api_error("修订记录的编辑侧无效。", 400)
    restore_value = rev["prev"] or ""
    old_value = seg.get(side) or ""
    if restore_value == old_value:
        return api_error("当前内容已经与该历史版本一致。", 409)
    paper_id = seg["paper_id"]
    coordinator.cancel_segment(seg["id"])
    target = "en" if side == "zh" else "zh"
    new_state = "zh_to_en" if side == "zh" else "en_to_zh"
    restoring_empty = not restore_value.strip()
    if restoring_empty:
        # Restoring the "before first translation" empty version must not clear the
        # other language side: leave the segment pending instead of auto-syncing.
        if side == "zh":
            new_state, target = "untranslated", "zh"
        else:
            new_state, target = "zh_to_en", "en"
    now = dbm.utcnow()
    with dbm.db() as conn:
        row = conn.execute("SELECT * FROM segments WHERE id=?", (seg["id"],)).fetchone()
        if row is None:
            return api_error("段落不存在。", 404)
        old_value = row[side] or ""
        if restore_value == old_value:
            return api_error("当前内容已经与该历史版本一致。", 409)
        conn.execute(
            "UPDATE segments SET %s=?, sync_state=?, sync_target=?, error=NULL, warn=NULL, rev=rev+1, updated_at=?"
            " WHERE id=?" % side,
            (restore_value, new_state, target, now, row["id"]),
        )
        dbm.add_revision(
            conn, paper_id, row["id"], side, "restore", old_value, restore_value,
            {"restored_from": rev_id, "from_action": rev["action"]},
        )
        if row["kind"] == "title":
            new_en = restore_value if side == "en" else (row["en"] or "")
            new_zh = restore_value if side == "zh" else (row["zh"] or "")
            prow = conn.execute("SELECT title FROM papers WHERE id=?", (paper_id,)).fetchone()
            _refresh_title_paper(conn, paper_id, now, new_en, new_zh, prow["title"] if prow else "")
        else:
            conn.execute("UPDATE papers SET updated_at=? WHERE id=?", (now, paper_id))
    fresh = dbm.get_segment(rev["segment_id"])
    publish(paper_id, {"type": "segment", "segment": fresh})
    scheduled = False
    if not restoring_empty:
        scheduled = coordinator.schedule_sync(rev["segment_id"], delay_ms=80)
    return jsonify({"segment": fresh, "scheduled": scheduled, "restored": True})


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------

def _export_filename(paper_title: str, lang: str, ext: str) -> str:
    safe = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', " ", paper_title or "paper")
    safe = re.sub(r"\s+", " ", safe).strip().strip(".")[:72] or "paper"
    suffix = {"en": "_EN", "zh": "_ZH", "bi": "_Bilingual"}.get(lang, "")
    return "%s%s.%s" % (safe, suffix, ext)


@app.get("/api/papers/<paper_id>/export")
def export_paper(paper_id: str):
    row = dbm.get_paper_row(paper_id)
    if not row:
        return api_error("论文不存在或已被删除。", 404)
    fmt = (request.args.get("format") or "docx").lower()
    lang = (request.args.get("lang") or "en").lower()
    if fmt not in ("docx", "pdf", "tex", "md", "txt", "json"):
        return api_error("不支持的导出格式。", 400)
    if lang not in ("en", "zh", "bi"):
        return api_error("不支持的导出语言。", 400)
    if fmt == "tex" and lang == "bi":
        return api_error("LaTeX 导出仅支持单一语言（英文稿或中文稿），请选择其中一个。", 400)
    if fmt == "json":
        lang_for_name = "all"
    else:
        lang_for_name = lang
    tracked = request.args.get("tracked") == "1"
    baseline = None
    if tracked and fmt != "docx":
        return api_error("原生修订仅支持 Word 文档。", 400)
    if tracked:
        base_id = request.args.get("baseline", "source")
        with dbm.db() as conn:
            conn.execute("BEGIN")
            row = conn.execute("SELECT * FROM papers WHERE id=?", (paper_id,)).fetchone()
            if row is None:
                return api_error("论文不存在。", 404)
            row = dict(row)
            segments = [dbm.serialize_segment(r) for r in conn.execute(
                "SELECT * FROM segments WHERE paper_id=? ORDER BY seq", (paper_id,))]
            if base_id == "source":
                baseline = [dict(s, en=s["en_source"], zh=s["zh_source"]) for s in segments]
            else:
                saved = snapshots.read(conn, paper_id, base_id)
                if saved is None:
                    return api_error("对比快照不存在，请重新选择。", 404)
                baseline = [dbm.serialize_segment(r) for r in saved["segments"]]
    else:
        segments = dbm.get_segments(paper_id, include_hidden=True)
    paper_public = dbm.serialize_paper(row)
    paper_meta = dbm.get_paper_meta(row)
    filename = _export_filename(row["title"], lang_for_name, "json" if fmt == "json" else fmt)
    assets_dir = str(DATA_DIR / "uploads" / paper_id)
    try:
        if fmt == "docx":
            if tracked:
                filename = filename[:-5] + "_修订.docx"
            data = exporters.export_docx(segments, lang, paper_public, assets_dir=assets_dir, baseline=baseline)
            mimetype = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
        elif fmt == "pdf":
            data = exporters.export_pdf(segments, lang, paper_public, assets_dir=assets_dir)
            mimetype = "application/pdf"
        elif fmt == "tex":
            data = exporters.render_tex(segments, lang, paper_meta).encode("utf-8")
            mimetype = "text/x-tex"
        elif fmt == "md":
            data = exporters.export_markdown(segments, lang, paper_public).encode("utf-8")
            mimetype = "text/markdown"
        elif fmt == "txt":
            data = exporters.export_txt(segments, lang, paper_public).encode("utf-8-sig")
            mimetype = "text/plain"
        else:
            with dbm.db() as conn:
                rev_rows = conn.execute(
                    "SELECT id, segment_id, side, action, prev, next, meta, created_at FROM revisions"
                    " WHERE paper_id=? ORDER BY id DESC",
                    (paper_id,),
                ).fetchall()
            revisions = []
            for r in rev_rows:
                revisions.append(
                    {
                        "id": r["id"], "segment_id": r["segment_id"], "side": r["side"], "action": r["action"],
                        "prev": r["prev"], "next": r["next"], "meta": dbm._loads(r["meta"], {}),
                        "created_at": r["created_at"],
                    }
                )
            backup_paper = dict(paper_public)
            backup_paper["meta"] = paper_meta
            data = exporters.export_json(backup_paper, segments, dbm.get_glossary(paper_id), revisions).encode("utf-8")
            mimetype = "application/json; charset=utf-8"
    except exporters.ExportError as exc:
        return api_error(str(exc), 400, "export_failed")
    except Exception as exc:
        traceback.print_exc()
        return api_error("导出失败：%s" % str(exc)[:160], 500, "export_failed")

    ascii_fallback = "paperweave-%s%s.%s" % (lang_for_name, "-tracked" if tracked else "", fmt)
    resp = Response(data, mimetype=mimetype)
    if tracked:
        resp.headers["X-PaperWeave-Tracked"] = "1"
    resp.headers["Content-Disposition"] = (
        "attachment; filename=\"%s\"; filename*=UTF-8''%s" % (ascii_fallback, quote(filename))
    )
    resp.headers["Content-Length"] = str(len(data))
    return resp


# ---------------------------------------------------------------------------
# SSE
# ---------------------------------------------------------------------------

@app.get("/api/papers/<paper_id>/events")
def paper_events(paper_id: str):
    if not dbm.get_paper_row(paper_id):
        return api_error("论文不存在或已被删除。", 404)
    q: queue.Queue = queue.Queue(maxsize=500)
    with _subs_lock:
        _subscribers[paper_id].append(q)

    def gen():
        try:
            yield "retry: 1500\n\n"
            yield "data: " + json.dumps({"type": "hello", "paper_id": paper_id}) + "\n\n"
            while True:
                try:
                    msg = q.get(timeout=10)
                    yield "data: " + msg + "\n\n"
                except queue.Empty:
                    yield ": ping\n\n"
        except GeneratorExit:
            raise
        finally:
            with _subs_lock:
                try:
                    _subscribers[paper_id].remove(q)
                except ValueError:
                    pass
                if not _subscribers.get(paper_id):
                    _subscribers.pop(paper_id, None)

    resp = Response(stream_with_context(gen()), mimetype="text/event-stream")
    resp.headers["Cache-Control"] = "no-cache, no-transform"
    resp.headers["X-Accel-Buffering"] = "no"
    resp.headers["Connection"] = "keep-alive"
    return resp


# ---------------------------------------------------------------------------
# Error handlers
# ---------------------------------------------------------------------------

@app.errorhandler(404)
def handle_404(err):
    if request.path.startswith("/api/"):
        return api_error("接口不存在。", 404)
    return err.get_response()


@app.errorhandler(405)
def handle_405(err):
    if request.path.startswith("/api/"):
        return api_error("请求方法不被支持。", 405)
    return err.get_response()


@app.errorhandler(413)
def handle_413(err):
    if request.path.startswith("/api/"):
        return api_error("上传文件过大，最大支持 40 MB。", 413)
    return err.get_response()


@app.errorhandler(Exception)
def handle_unexpected(err):
    from werkzeug.exceptions import HTTPException

    if isinstance(err, HTTPException):
        return err
    if request.path.startswith("/api/"):
        traceback.print_exc()
        return api_error("本机服务出现错误，请检查终端日志。", 500)
    raise err


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="PaperWeave 纸间 · 双语论文精修工作台")
    parser.add_argument("--host", default=os.environ.get("PAPERWEAVE_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PAPERWEAVE_PORT", "5180")))
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        parser.error("请仅绑定 127.0.0.1、localhost 或 ::1。")
    debug = os.environ.get("PAPERWEAVE_DEBUG") == "1"
    if not debug:
        logging.getLogger("werkzeug").setLevel(logging.ERROR)
    url = "http://%s:%d" % ("[::1]" if args.host == "::1" else args.host, args.port)
    print("")
    print("  纸间 PaperWeave · 双语论文精修工作台")
    print("  ------------------------------------------------")
    print("  本地地址 : %s" % url)
    print("  数据目录 : %s" % DATA_DIR)
    print("  按 Ctrl+C 停止服务")
    print("")
    if not args.no_browser and os.environ.get("PAPERWEAVE_NO_BROWSER") != "1":
        threading.Timer(1.1, lambda: webbrowser.open(url)).start()
    app.run(host=args.host, port=args.port, debug=debug, threaded=True, use_reloader=False)


if __name__ == "__main__":
    main()
