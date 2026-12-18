"""SQLite persistence layer for PaperWeave.

Every operation opens a short-lived connection; background translators and
request handlers can therefore share the same helpers safely (WAL mode).
"""
from __future__ import annotations

import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

DB_PATH: str = ""
DATA_DIR: str = ""

SCHEMA = """
CREATE TABLE IF NOT EXISTS papers (
    id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    authors TEXT NOT NULL DEFAULT '',
    venue TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'polishing',
    source_format TEXT NOT NULL DEFAULT 'blank',
    source_filename TEXT NOT NULL DEFAULT '',
    source_path TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    meta TEXT NOT NULL DEFAULT '{}',
    is_demo INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS segments (
    id TEXT PRIMARY KEY,
    paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    kind TEXT NOT NULL DEFAULT 'paragraph',
    level INTEGER NOT NULL DEFAULT 0,
    section TEXT NOT NULL DEFAULT '',
    en TEXT NOT NULL DEFAULT '',
    zh TEXT NOT NULL DEFAULT '',
    en_source TEXT NOT NULL DEFAULT '',
    zh_source TEXT NOT NULL DEFAULT '',
    sync_state TEXT NOT NULL DEFAULT 'synced',
    sync_target TEXT,
    error TEXT,
    warn TEXT,
    rev INTEGER NOT NULL DEFAULT 1,
    tex_cmd TEXT NOT NULL DEFAULT '',
    tex_opt TEXT NOT NULL DEFAULT '',
    meta TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_segments_paper ON segments(paper_id, seq);
CREATE INDEX IF NOT EXISTS idx_segments_state ON segments(paper_id, sync_state);

CREATE TABLE IF NOT EXISTS glossary (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    en TEXT NOT NULL,
    zh TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    UNIQUE(paper_id, en)
);

CREATE TABLE IF NOT EXISTS snapshots (
    id TEXT PRIMARY KEY,
    paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL,
    automatic INTEGER NOT NULL,
    segment_count INTEGER NOT NULL,
    note_count INTEGER NOT NULL,
    term_count INTEGER NOT NULL,
    payload BLOB NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_snapshots_paper ON snapshots(paper_id, created_at DESC);

CREATE TABLE IF NOT EXISTS revisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    segment_id TEXT NOT NULL,
    side TEXT NOT NULL,
    action TEXT NOT NULL,
    prev TEXT NOT NULL DEFAULT '',
    next TEXT NOT NULL DEFAULT '',
    meta TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_revisions_paper ON revisions(paper_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_revisions_seg ON revisions(segment_id, id DESC);
"""

PAPER_STATUSES = ("draft", "polishing", "review", "done")
SOURCE_FORMATS = ("pdf", "docx", "tex", "md", "txt", "blank")
LOCKED_COMMAND_PREFIXES = ()


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def new_id() -> str:
    return uuid.uuid4().hex[:12]


def init(db_path: str) -> None:
    global DB_PATH, DATA_DIR
    DB_PATH = db_path
    DATA_DIR = os.path.dirname(db_path)
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=20)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


@contextmanager
def db():
    conn = sqlite3.connect(DB_PATH, timeout=25)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=12000")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _loads(value, default):
    if not value:
        return default
    try:
        parsed = json.loads(value)
        return parsed if isinstance(parsed, type(default)) else default
    except (ValueError, TypeError):
        return default


def serialize_segment(row) -> dict:
    return {
        "id": row["id"],
        "paper_id": row["paper_id"],
        "seq": row["seq"],
        "kind": row["kind"],
        "level": row["level"],
        "section": row["section"],
        "en": row["en"],
        "zh": row["zh"],
        "en_source": row["en_source"],
        "zh_source": row["zh_source"],
        "sync_state": row["sync_state"],
        "sync_target": row["sync_target"],
        "error": row["error"],
        "warn": row["warn"],
        "rev": row["rev"],
        "tex_cmd": row["tex_cmd"],
        "tex_opt": row["tex_opt"],
        "meta": _loads(row["meta"], {}),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def serialize_paper(row, stats=None, meta=None) -> dict:
    paper_meta = _loads(row["meta"], {}) if meta is None else meta
    out = {
        "id": row["id"],
        "title": row["title"],
        "authors": row["authors"],
        "venue": row["venue"],
        "status": row["status"],
        "source_format": row["source_format"],
        "source_filename": row["source_filename"],
        "notes": row["notes"],
        "is_demo": bool(row["is_demo"]),
        "restore_id": paper_meta.get("restore_id", ""),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "warnings": paper_meta.get("warnings") or [],
    }
    if stats is not None:
        out["stats"] = stats
    return out


def get_paper_row(paper_id: str):
    with db() as conn:
        row = conn.execute("SELECT * FROM papers WHERE id=?", (paper_id,)).fetchone()
        return dict(row) if row else None


def get_paper_meta(row_or_id) -> dict:
    if isinstance(row_or_id, str):
        row = get_paper_row(row_or_id)
        return _loads(row["meta"], {}) if row else {}
    return _loads(row_or_id["meta"], {})


def get_segments(paper_id: str, include_hidden: bool = True) -> list[dict]:
    with db() as conn:
        rows = conn.execute(
            "SELECT * FROM segments WHERE paper_id=? ORDER BY seq, rowid", (paper_id,)
        ).fetchall()
    segments = [serialize_segment(r) for r in rows]
    if not include_hidden:
        segments = [s for s in segments if not s["meta"].get("hidden")]
    return segments


def get_segment(seg_id: str) -> dict | None:
    with db() as conn:
        row = conn.execute("SELECT * FROM segments WHERE id=?", (seg_id,)).fetchone()
        return serialize_segment(row) if row else None


def get_glossary(paper_id: str) -> list[dict]:
    with db() as conn:
        rows = conn.execute(
            "SELECT id, en, zh, note, created_at FROM glossary WHERE paper_id=? ORDER BY id",
            (paper_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def add_revision(
    conn,
    paper_id: str,
    seg_id: str,
    side: str,
    action: str,
    prev: str,
    next_value: str,
    meta: dict | None = None,
) -> int | None:
    """Insert a revision row on an open connection. Skips no-op changes."""
    if (prev or "") == (next_value or ""):
        return None
    cur = conn.execute(
        "INSERT INTO revisions(paper_id, segment_id, side, action, prev, next, meta, created_at)"
        " VALUES (?,?,?,?,?,?,?,?)",
        (
            paper_id,
            seg_id,
            side,
            action,
            prev or "",
            next_value or "",
            json.dumps(meta or {}, ensure_ascii=False),
            utcnow(),
        ),
    )
    return cur.lastrowid


def create_paper(
    *,
    title: str,
    authors: str = "",
    venue: str = "",
    status: str = "polishing",
    source_format: str = "blank",
    source_filename: str = "",
    source_path: str = "",
    notes: str = "",
    meta: dict | None = None,
    blocks: list[dict],
    glossary: list[dict] | None = None,
    is_demo: bool = False,
    paper_id: str | None = None,
) -> str:
    """Create a paper and its segments in one transaction.

    Each block may provide: kind, text, level, section, tex_cmd, tex_opt,
    meta, en, zh, en_source, zh_source. Missing en/zh default to text / ''.
    """
    if status not in PAPER_STATUSES:
        status = "polishing"
    pid = paper_id or new_id()
    now = utcnow()
    with db() as conn:
        conn.execute(
            "INSERT INTO papers(id, title, authors, venue, status, source_format, source_filename,"
            " source_path, notes, meta, is_demo, created_at, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                pid,
                title.strip() or "未命名论文",
                authors or "",
                venue or "",
                status,
                source_format,
                source_filename or "",
                source_path or "",
                notes or "",
                json.dumps(meta or {}, ensure_ascii=False),
                1 if is_demo else 0,
                now,
                now,
            ),
        )
        for seq, b in enumerate(blocks):
            kind = b.get("kind", "paragraph")
            en_source = b.get("en_source", b.get("en", b.get("text", "")) if kind != "locked" else b.get("text", b.get("en", "")))
            en = b.get("en", en_source)
            zh = b.get("zh", "")
            if kind == "locked":
                en_source = b.get("text", b.get("en", ""))
                en = en_source
                zh = b.get("zh", "")
                sync_state = "locked"
                sync_target = None
            else:
                if b.get("sync_state"):
                    sync_state = b["sync_state"]
                    sync_target = b.get("sync_target")
                elif zh.strip():
                    sync_state, sync_target = "synced", None
                elif en.strip():
                    sync_state, sync_target = "untranslated", "zh"
                else:
                    sync_state, sync_target = "synced", None
            conn.execute(
                "INSERT INTO segments(id, paper_id, seq, kind, level, section, en, zh, en_source,"
                " zh_source, sync_state, sync_target, error, warn, rev, tex_cmd, tex_opt, meta,"
                " created_at, updated_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    b.get("id") or new_id(),
                    pid,
                    seq,
                    kind,
                    int(b.get("level") or 0),
                    b.get("section", "") or "",
                    en,
                    zh,
                    en_source,
                    b.get("zh_source", zh if zh.strip() else ""),
                    sync_state,
                    sync_target,
                    None,
                    None,
                    int(b.get("rev") or 1),
                    b.get("tex_cmd", "") or "",
                    b.get("tex_opt", "") or "",
                    json.dumps(b.get("meta") or {}, ensure_ascii=False),
                    now,
                    now,
                ),
            )
        if glossary:
            seen = set()
            for term in glossary:
                en_term = (term.get("en") or "").strip()
                zh_term = (term.get("zh") or "").strip()
                if not en_term or not zh_term or en_term.lower() in seen:
                    continue
                seen.add(en_term.lower())
                conn.execute(
                    "INSERT OR IGNORE INTO glossary(paper_id, en, zh, note, created_at) VALUES (?,?,?,?,?)",
                    (pid, en_term, zh_term, (term.get("note") or "").strip(), now),
                )
    return pid
