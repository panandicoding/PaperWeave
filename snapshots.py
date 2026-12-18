"""In-place manuscript versions. Payloads are private to one SQLite database."""
from __future__ import annotations

import hashlib
import json
import zlib

import db as dbm

_PUBLIC = "id,name,created_at,automatic,segment_count,note_count,term_count"
_FIELDS = ("title", "authors", "venue", "status", "notes", "meta")


def state(conn, paper_id):
    paper = conn.execute("SELECT * FROM papers WHERE id=?", (paper_id,)).fetchone()
    if paper is None:
        return None
    blocks = conn.execute("SELECT * FROM segments WHERE paper_id=? ORDER BY seq", (paper_id,))
    terms = conn.execute("SELECT en,zh,note,created_at FROM glossary WHERE paper_id=? ORDER BY id", (paper_id,))
    return {"paper": {k: paper[k] for k in _FIELDS}, "segments": list(map(dict, blocks)),
            "glossary": list(map(dict, terms))}


def _encode(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode()


def fingerprint(data):
    return hashlib.sha256(_encode(data)).hexdigest()


def listing(conn, paper_id):
    rows = conn.execute(f"SELECT {_PUBLIC} FROM snapshots WHERE paper_id=? ORDER BY rowid DESC", (paper_id,))
    return list(map(dict, rows))


def save(conn, paper_id, data, name, automatic=False):
    sid = dbm.new_id()
    metadata = [dbm._loads(seg["meta"], {}) for seg in data["segments"]]
    values = (sid, name, dbm.utcnow(), int(automatic), sum(not m.get("hidden") for m in metadata),
              sum(bool(m.get("review_note")) for m in metadata), len(data["glossary"]))
    conn.execute(f"INSERT INTO snapshots({_PUBLIC},paper_id,payload) VALUES (?,?,?,?,?,?,?,?,?)",
                 (*values, paper_id, zlib.compress(_encode(data))))
    return dict(zip(_PUBLIC.split(","), values))


def read(conn, paper_id, sid):
    row = conn.execute("SELECT payload FROM snapshots WHERE paper_id=? AND id=?", (paper_id, sid)).fetchone()
    if row is None:
        return None
    return json.loads(zlib.decompress(row["payload"]))


def restore(conn, paper_id, current, target):
    """Caller holds a write transaction. Safety copy and replacement commit together."""
    backup = save(conn, paper_id, current, "回滚前的自动快照", automatic=True)
    now = dbm.utcnow()
    # Keep block IDs for history, but never reuse a revision or a note version,
    # even when a previously removed block reappears in a later restore.
    watermark = dbm._loads(current["paper"]["meta"], {}).get("restore_watermark", 0)
    for row in current["segments"] + target["segments"]:
        watermark = max(watermark, row["rev"], dbm._loads(row["meta"], {}).get("note_version", 0))
    version = watermark + 1
    paper = target["paper"]
    meta = dbm._loads(paper["meta"], {})
    meta.update(restore_id=backup["id"], restore_watermark=version)
    paper["meta"] = json.dumps(meta, ensure_ascii=False)
    conn.execute("UPDATE papers SET " + ",".join(f"{key}=?" for key in _FIELDS) + ",updated_at=? WHERE id=?",
                 (*(paper[key] for key in _FIELDS), now, paper_id))
    conn.execute("DELETE FROM segments WHERE paper_id=?", (paper_id,))
    # Use the database schema for column names, never untrusted text.
    columns = [col["name"] for col in conn.execute("PRAGMA table_info(segments)")]
    sql = "INSERT INTO segments (" + ",".join(columns) + ") VALUES (" + ",".join("?" for _ in columns) + ")"
    for block in target["segments"]:
        metadata = dbm._loads(block["meta"], {})
        metadata["note_version"] = version
        block.update(paper_id=paper_id, updated_at=now, rev=version, meta=json.dumps(metadata, ensure_ascii=False))
        if block["sync_state"] == "translating":
            block["sync_state"] = "zh_to_en" if block["sync_target"] == "en" else "en_to_zh"
            block["error"] = None
        conn.execute(sql, [block[key] for key in columns])
    conn.execute("DELETE FROM glossary WHERE paper_id=?", (paper_id,))
    conn.executemany("INSERT INTO glossary (paper_id,en,zh,note,created_at) VALUES (?,?,?,?,?)",
                     [(paper_id, term["en"], term["zh"], term["note"], term["created_at"])
                      for term in target["glossary"]])
    return backup
