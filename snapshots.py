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


def _visible(data):
    return {s["id"]: s for s in data["segments"] if not dbm._loads(s["meta"], {}).get("hidden")}


def restorable(before, after):
    old, new = _visible(before), _visible(after)
    return {key for key in old.keys() & new.keys()
            if old[key]["kind"] == new[key]["kind"] != "locked"
            and any(old[key][side] != new[key][side] for side in ("en", "zh"))}


def _note(row):
    note = dbm._loads(row.get("meta"), {}).get("review_note")
    if not note:
        return ""
    return ("已解决 · " if note.get("resolved") else "待处理 · ") + note["text"]


def compare(before, after):
    """Compare content, ignoring storage IDs, translation jobs and timestamps."""
    import qa

    changes = []
    old, new = _visible(before), _visible(after)
    eligible = restorable(before, after)
    labels = {"title": "标题", "heading": "小节", "paragraph": "正文", "locked": "锁定内容"}
    # Inserting a paragraph renumbers later rows. Only stable IDs establish identity.
    for key in sorted(old.keys() | new.keys(), key=lambda k: (new.get(k, old.get(k))["seq"], k)):
        a, b = old.get(key, {}), new.get(key, {})
        block = b or a
        location = dict(id=key, seq=block["seq"], label=labels.get(block["kind"], "正文"),
                        section=block["section"][:100])
        action = "added" if not a else "removed" if not b else "edited"
        fields = []
        for side in ("en", "zh"):
            left, right = a.get(side, ""), b.get(side, "")
            if left != right:
                fields.append(dict(key=side, before=left, after=right,
                                   numbers=qa.extract_numbers(left) != qa.extract_numbers(right)))
        if fields or action != "edited":
            changes.append(dict(**location, category="text", action=action, fields=fields,
                                selectable=key in eligible))
        prev, curr = _note(a), _note(b)
        if prev != curr:
            changes.append(dict(**location, category="note", fields=[
                dict(key="note", before=prev, after=curr)]))

    left, right = ({t["en"]: t for t in data["glossary"]} for data in (before, after))
    for term in sorted(left.keys() | right.keys()):
        a, b = left.get(term, {}), right.get(term, {})
        fields = [dict(key=k, before=a.get(k, ""), after=b.get(k, "")) for k in ("zh", "note")
                  if a.get(k, "") != b.get(k, "")]
        if fields:
            changes.append(dict(category="term", label=term, fields=fields))

    for field, label in (("title", "论文标题"), ("authors", "作者"), ("venue", "期刊或会议"),
                         ("status", "论文状态"), ("notes", "写作偏好")):
        prev, curr = before["paper"][field], after["paper"][field]
        if prev != curr:
            changes.append(dict(category="info", label=label, fields=[
                dict(key=field, before=prev, after=curr)]))
    return changes


def restore_selected(conn, paper_id, current, target, sid, ids):
    """Copy only the bilingual text and sync direction. Keep live notes and original sources."""
    backup = save(conn, paper_id, current, f"恢复 {len(ids)} 段前的自动快照", automatic=True)
    now = dbm.utcnow()
    old = _visible(target)
    meta = dbm._loads(current["paper"]["meta"], {})
    meta["restore_id"] = backup["id"]
    title = current["paper"]["title"]
    for row in current["segments"]:
        key = row["id"]
        if key not in ids:
            continue
        saved = old[key]
        target_side = saved["sync_target"]
        sync_state = saved["sync_state"]
        if sync_state in ("translating", "error"):
            sync_state = "zh_to_en" if target_side == "en" else "en_to_zh"
        conn.execute("UPDATE segments SET en=?,zh=?,sync_state=?,sync_target=?,error=NULL,warn=NULL,"
                     "rev=rev+1,updated_at=? WHERE paper_id=? AND id=?",
                     (saved["en"], saved["zh"], sync_state, target_side, now, paper_id, key))
        for side in ("en", "zh"):
            dbm.add_revision(conn, paper_id, key, side, "snapshot", row[side], saved[side],
                             {"snapshot_id": sid})
        if row["kind"] == "title":
            title = target["paper"]["title"]
    conn.execute("UPDATE papers SET meta=?,title=?,updated_at=? WHERE id=?",
                 (json.dumps(meta, ensure_ascii=False), title, now, paper_id))
    return backup
