"""Debounced bilingual synchronisation, batch translation jobs and SSE fan-out."""
from __future__ import annotations

import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor, as_completed

import db as dbm
import engine
import llm
import settings as settings_mod

PENDING_STATES = ("untranslated", "zh_to_en", "en_to_zh", "error")


class CancelToken:
    def __init__(self):
        self._event = threading.Event()

    def cancel(self):
        self._event.set()

    def is_set(self) -> bool:
        return self._event.is_set()


class ConflictError(Exception):
    pass


class Coordinator:
    def __init__(self, publish):
        self.publish = publish
        self.lock = threading.RLock()
        self.timers: dict[str, threading.Timer] = {}
        self.tokens: dict[str, CancelToken] = {}
        self.jobs: dict[str, dict] = {}

    # ------------------------------------------------------------------ tokens
    def _new_token(self, seg_id: str) -> CancelToken:
        token = CancelToken()
        with self.lock:
            self.tokens[seg_id] = token
        return token

    def _release_token(self, seg_id: str, token: CancelToken) -> None:
        with self.lock:
            if self.tokens.get(seg_id) is token:
                self.tokens.pop(seg_id, None)

    def cancel_segment(self, seg_id: str) -> None:
        with self.lock:
            timer = self.timers.pop(seg_id, None)
            token = self.tokens.pop(seg_id, None)
        if timer is not None:
            timer.cancel()
        if token is not None:
            token.cancel()

    # ------------------------------------------------------------- debounce
    def schedule_sync(self, seg_id: str, delay_ms: int | None = None) -> bool:
        s = settings_mod.load_settings()
        if not s.get("auto_sync", True):
            return False
        if not settings_mod.is_configured(s):
            return False
        delay = int(s.get("sync_delay_ms", 600)) if delay_ms is None else int(delay_ms)
        delay = max(40, min(3000, delay))
        self.cancel_segment(seg_id)
        token = self._new_token(seg_id)
        timer = threading.Timer(delay / 1000.0, self._timer_fire, args=(seg_id, token))
        timer.daemon = True
        with self.lock:
            self.timers[seg_id] = timer
        timer.start()
        return True

    def _timer_fire(self, seg_id: str, token: CancelToken) -> None:
        if token.is_set():
            return
        with self.lock:
            if self.tokens.get(seg_id) is not token:
                return
            self.timers.pop(seg_id, None)
        self._run_sync(seg_id, token, action="translate")

    # -------------------------------------------------------------- state ops
    def _superseded(self, seg_id: str, token: CancelToken) -> bool:
        """True if another token has taken over this segment since ``token``."""
        with self.lock:
            current = self.tokens.get(seg_id)
            return current is not None and current is not token

    def _reset_canceled(self, seg_id: str, start_rev: int, target: str, token: CancelToken) -> None:
        if self._superseded(seg_id, token):
            return
        pending = "zh_to_en" if target == "en" else "en_to_zh"
        now = dbm.utcnow()
        changed = False
        paper_id = None
        with dbm.db() as conn:
            row = conn.execute("SELECT paper_id FROM segments WHERE id=?", (seg_id,)).fetchone()
            paper_id = row["paper_id"] if row else None
            cur = conn.execute(
                "UPDATE segments SET sync_state=?, error=NULL, updated_at=? "
                "WHERE id=? AND rev=? AND sync_state='translating' AND sync_target=?",
                (pending, now, seg_id, start_rev, target),
            )
            changed = cur.rowcount > 0
        if changed and paper_id:
            seg = dbm.get_segment(seg_id)
            if seg:
                self.publish(paper_id, {"type": "segment", "segment": seg})

    def _mark_error(self, seg_id: str, start_rev: int, target: str, message: str, token: CancelToken) -> None:
        if self._superseded(seg_id, token):
            return
        now = dbm.utcnow()
        message = (message or "翻译失败，请稍后重试。").strip()[:600]
        changed = False
        paper_id = None
        with dbm.db() as conn:
            row = conn.execute("SELECT paper_id FROM segments WHERE id=?", (seg_id,)).fetchone()
            paper_id = row["paper_id"] if row else None
            cur = conn.execute(
                "UPDATE segments SET sync_state='error', error=?, updated_at=? "
                "WHERE id=? AND rev=? AND sync_state='translating' AND sync_target=?",
                (message, now, seg_id, start_rev, target),
            )
            changed = cur.rowcount > 0
        if changed and paper_id:
            seg = dbm.get_segment(seg_id)
            if seg:
                self.publish(paper_id, {"type": "segment", "segment": seg})

    # ----------------------------------------------------------- one segment
    def _run_sync(self, seg_id: str, token: CancelToken, action: str = "translate") -> dict:
        """Translate a segment whose DB state is already pending/untranslated/error."""
        start_rev = None
        target = None
        progress_state = {"chars": 0, "last": 0.0}
        try:
            seg = dbm.get_segment(seg_id)
            if not seg or seg["kind"] == "locked":
                return {"status": "skipped"}
            paper_id = seg["paper_id"]
            paper = dbm.get_paper_row(paper_id)
            if not paper:
                return {"status": "skipped"}
            target = seg.get("sync_target")
            state = seg.get("sync_state")
            if state not in PENDING_STATES + ("translating",):
                return {"status": "skipped"}
            if target not in ("en", "zh"):
                if state == "untranslated":
                    target = "zh"
                elif state == "zh_to_en":
                    target = "en"
                elif state == "en_to_zh":
                    target = "zh"
                elif state == "error":
                    target = "zh" if not (seg.get("zh") or "").strip() else "en"
                else:
                    return {"status": "skipped"}
            source_side = "zh" if target == "en" else "en"
            start_rev = seg["rev"]
            source_text = seg.get(source_side) or ""
            now = dbm.utcnow()

            # Atomically enter the translating state at the revision we read.
            with dbm.db() as conn:
                cur = conn.execute(
                    "UPDATE segments SET sync_state='translating', sync_target=?, error=NULL, updated_at=? "
                    "WHERE id=? AND rev=? AND sync_state IN ('untranslated','zh_to_en','en_to_zh','error','translating')",
                    (target, now, seg_id, start_rev),
                )
                if cur.rowcount == 0:
                    return {"status": "stale"}
            seg = dbm.get_segment(seg_id)
            if not seg:
                return {"status": "skipped"}
            self.publish(paper_id, {"type": "segment", "segment": seg})
            if token.is_set():
                raise llm.CanceledError()

            # Empty source => clear the target side.
            if not source_text.strip():
                changed = False
                with dbm.db() as conn:
                    row = conn.execute("SELECT * FROM segments WHERE id=?", (seg_id,)).fetchone()
                    if row and row["rev"] == start_rev and row["sync_state"] == "translating" and row["sync_target"] == target:
                        now2 = dbm.utcnow()
                        prev = row[target] or ""
                        cur = conn.execute(
                            "UPDATE segments SET %s='', sync_state='synced', sync_target=NULL, error=NULL, warn=NULL,"
                            " rev=rev+1, updated_at=? WHERE id=? AND rev=? AND sync_state='translating'" % target,
                            (now2, seg_id, start_rev),
                        )
                        if cur.rowcount:
                            dbm.add_revision(conn, paper_id, seg_id, target, action, prev, "", {"reason": "source_empty"})
                            conn.execute("UPDATE papers SET updated_at=? WHERE id=?", (now2, paper_id))
                            changed = True
                if changed:
                    fresh = dbm.get_segment(seg_id)
                    if fresh:
                        self.publish(paper_id, {"type": "segment", "segment": fresh})
                return {"status": "ok", "empty": True}

            segments = dbm.get_segments(paper_id, include_hidden=False)
            glossary = dbm.get_glossary(paper_id)
            s = settings_mod.load_settings()

            def on_delta(piece: str):
                progress_state["chars"] += len(piece)
                now_t = time.monotonic()
                if now_t - progress_state["last"] >= 0.35:
                    progress_state["last"] = now_t
                    self.publish(
                        paper_id,
                        {
                            "type": "segment_progress",
                            "id": seg_id,
                            "target": target,
                            "chars": progress_state["chars"],
                        },
                    )

            result = engine.translate_segment(
                seg, target, segments, paper, glossary, s, cancel=token, on_delta=on_delta
            )
            if token.is_set():
                raise llm.CanceledError()

            new_text = result["text"]
            warn = result.get("warn")
            changed = False
            with dbm.db() as conn:
                row = conn.execute("SELECT * FROM segments WHERE id=?", (seg_id,)).fetchone()
                if (
                    row is None
                    or row["rev"] != start_rev
                    or row["sync_state"] != "translating"
                    or row["sync_target"] != target
                ):
                    return {"status": "stale"}
                now2 = dbm.utcnow()
                prev = row[target] or ""
                sets = [
                    "%s=?" % target,
                    "sync_state='synced'",
                    "sync_target=NULL",
                    "error=NULL",
                    "warn=?",
                    "rev=rev+1",
                    "updated_at=?",
                ]
                params: list = [new_text, warn, now2]
                if target == "zh" and not (row["zh_source"] or "").strip() and new_text.strip():
                    sets.append("zh_source=?")
                    params.append(new_text)
                params.extend([seg_id, start_rev, target])
                cur = conn.execute(
                    "UPDATE segments SET " + ", ".join(sets)
                    + " WHERE id=? AND rev=? AND sync_state='translating' AND sync_target=?",
                    params,
                )
                if cur.rowcount > 0:
                    dbm.add_revision(
                        conn,
                        paper_id,
                        seg_id,
                        target,
                        action,
                        prev,
                        new_text,
                        {"model": s.get("model"), "provider": s.get("provider"), "warn": bool(warn)},
                    )
                    if row["kind"] == "title":
                        new_en = new_text if target == "en" else (row["en"] or "")
                        new_zh = new_text if target == "zh" else (row["zh"] or "")
                        new_title = (new_en.strip() or new_zh.strip() or paper.get("title") or "未命名论文")[:300]
                        conn.execute("UPDATE papers SET title=?, updated_at=? WHERE id=?", (new_title, now2, paper_id))
                    else:
                        conn.execute("UPDATE papers SET updated_at=? WHERE id=?", (now2, paper_id))
                    changed = True
            if not changed:
                return {"status": "stale"}
            fresh = dbm.get_segment(seg_id)
            if fresh:
                self.publish(paper_id, {"type": "segment", "segment": fresh})
            return {"status": "ok"}

        except llm.CanceledError:
            if start_rev is not None and target in ("en", "zh"):
                self._reset_canceled(seg_id, start_rev, target, token)
            return {"status": "canceled"}
        except (llm.LLMError, engine.EngineError) as exc:
            message = getattr(exc, "message", None) or str(exc)
            if start_rev is not None and target in ("en", "zh"):
                self._mark_error(seg_id, start_rev, target, message, token)
            return {"status": "error", "error": message}
        except Exception as exc:  # pragma: no cover - defensive
            traceback.print_exc()
            if start_rev is not None and target in ("en", "zh"):
                self._mark_error(seg_id, start_rev, target, "同步时发生内部错误：%s" % str(exc)[:180], token)
            return {"status": "error", "error": str(exc)}
        finally:
            self._release_token(seg_id, token)

    # ---------------------------------------------------------------- sync now
    def sync_now(self, seg_id: str, side: str | None = None) -> dict:
        self.cancel_segment(seg_id)
        now = dbm.utcnow()
        with dbm.db() as conn:
            row = conn.execute("SELECT * FROM segments WHERE id=?", (seg_id,)).fetchone()
            if row is None:
                raise ConflictError("段落不存在。")
            if row["kind"] == "locked" or (dbm._loads(row["meta"], {}) or {}).get("hidden"):
                raise ConflictError("锁定内容不参与翻译。")
            paper_id = row["paper_id"]
            state = row["sync_state"]
            target = row["sync_target"]
            if side:
                if side not in ("en", "zh"):
                    raise ConflictError("无效的同步方向。")
                target = "en" if side == "zh" else "zh"
                new_state = "zh_to_en" if side == "zh" else "en_to_zh"
                conn.execute(
                    "UPDATE segments SET sync_state=?, sync_target=?, error=NULL, rev=rev+1, updated_at=? WHERE id=?",
                    (new_state, target, now, seg_id),
                )
            else:
                if state == "synced":
                    raise ConflictError("该段落已同步。")
                if state == "untranslated":
                    if not (row["en"] or "").strip() and not (row["zh"] or "").strip():
                        raise ConflictError("段落为空，无需翻译。")
                    target = "zh" if (row["zh"] or "").strip() == "" else "en"
                    new_state = "untranslated" if target == "zh" else "zh_to_en"
                elif state == "zh_to_en":
                    new_state, target = "zh_to_en", "en"
                elif state == "en_to_zh":
                    new_state, target = "en_to_zh", "zh"
                elif state == "error":
                    if target not in ("en", "zh"):
                        target = "zh" if not (row["zh"] or "").strip() else "en"
                    new_state = "zh_to_en" if target == "en" else "en_to_zh"
                elif state == "translating":
                    # Previous worker was cancelled by cancel_segment; restart with current target.
                    if target not in ("en", "zh"):
                        raise ConflictError("无法确定同步方向，请直接修改任一语言后重试。")
                    new_state = "zh_to_en" if target == "en" else "en_to_zh"
                else:
                    raise ConflictError("该段落当前不需要同步。")
                conn.execute(
                    "UPDATE segments SET sync_state=?, sync_target=?, error=NULL, rev=rev+1, updated_at=? WHERE id=?",
                    (new_state, target, now, seg_id),
                )
        fresh = dbm.get_segment(seg_id)
        if fresh:
            self.publish(paper_id, {"type": "segment", "segment": fresh})
        token = self._new_token(seg_id)
        threading.Thread(target=self._run_sync, args=(seg_id, token, "translate"), daemon=True).start()
        return {"ok": True}

    # ------------------------------------------------------------------- batch
    def _public_job(self, job: dict) -> dict:
        total = int(job["total"])
        done = int(job["done"])
        return {
            "id": job["id"],
            "paper_id": job["paper_id"],
            "type": job["type"],
            "total": total,
            "done": done,
            "failed": int(job["failed"]),
            "status": job["status"],
            "percent": int(round(done / total * 100)) if total else 0,
            "created_at": job["created_at"],
            "finished_at": job.get("finished_at"),
        }

    def active_job(self, paper_id: str) -> dict | None:
        with self.lock:
            for job in reversed(list(self.jobs.values())):
                if job["paper_id"] == paper_id and job["status"] == "running":
                    return self._public_job(job)
        return None

    def get_job(self, job_id: str) -> dict | None:
        with self.lock:
            job = self.jobs.get(job_id)
            return self._public_job(job) if job else None

    def _prune_jobs(self) -> None:
        with self.lock:
            finished = [j for j in self.jobs.values() if j["status"] != "running"]
            if len(finished) > 12:
                finished.sort(key=lambda j: j.get("finished_at") or "")
                for j in finished[:-12]:
                    self.jobs.pop(j["id"], None)

    def start_batch(self, paper_id: str) -> dict | None:
        """Translate every pending segment; returns job snapshot or None."""
        rows = dbm.get_segments(paper_id, include_hidden=False)
        pending = [
            s for s in rows
            if s["kind"] != "locked" and s["sync_state"] in PENDING_STATES
            and not (not (s.get("en") or "").strip() and not (s.get("zh") or "").strip())
        ]
        if not pending:
            return None
        job_id = "job_" + dbm.new_id()
        now = dbm.utcnow()
        job = {
            "id": job_id,
            "paper_id": paper_id,
            "type": "translate",
            "total": len(pending),
            "done": 0,
            "failed": 0,
            "status": "running",
            "created_at": now,
            "finished_at": None,
            "cancel_event": threading.Event(),
            "active": [],
        }
        with self.lock:
            self._prune_jobs()
            self.jobs[job_id] = job
            snapshot = self._public_job(job)
        self.publish(paper_id, {"type": "job", "job": snapshot})
        threading.Thread(
            target=self._run_batch, args=(job_id, [s["id"] for s in pending]), daemon=True
        ).start()
        return snapshot

    def _run_batch(self, job_id: str, seg_ids: list[str]) -> None:
        with self.lock:
            job = self.jobs.get(job_id)
        if job is None:
            return
        cancel_event: threading.Event = job["cancel_event"]
        s = settings_mod.load_settings()
        workers = max(1, min(6, int(s.get("concurrency", 3))))

        def task(sid: str) -> dict:
            # Register the cancel token and check the job's cancel flag under the
            # same lock used by cancel_job(), closing the race where a cancel
            # arrives between "not canceled yet" and "token registered".
            with self.lock:
                if cancel_event.is_set():
                    return {"status": "canceled"}
                timer = self.timers.pop(sid, None)
                old = self.tokens.get(sid)
                if old is not None:
                    old.cancel()
                token = CancelToken()
                self.tokens[sid] = token
                job["active"].append((sid, token))
            try:
                if timer is not None:
                    timer.cancel()
                if cancel_event.is_set():
                    token.cancel()
                res = self._run_sync(sid, token, action="translate")
                return res
            finally:
                with self.lock:
                    try:
                        job["active"].remove((sid, token))
                    except ValueError:
                        pass
                self._release_token(sid, token)

        def emit_progress():
            with self.lock:
                snap = self._public_job(job)
            self.publish(job["paper_id"], {"type": "job", "job": snap})

        try:
            with ThreadPoolExecutor(max_workers=workers) as ex:
                futures = {ex.submit(task, sid): sid for sid in seg_ids}
                for fut in as_completed(futures):
                    try:
                        res = fut.result()
                    except Exception:
                        traceback.print_exc()
                        res = {"status": "error"}
                    with self.lock:
                        job["done"] += 1
                        if res.get("status") == "error":
                            job["failed"] += 1
                    emit_progress()
        except Exception:
            traceback.print_exc()
        finally:
            with self.lock:
                if cancel_event.is_set():
                    job["status"] = "cancelled"
                else:
                    job["status"] = "done"
                job["finished_at"] = dbm.utcnow()
                snap = self._public_job(job)
            self.publish(job["paper_id"], {"type": "job", "job": snap})

    def cancel_job(self, job_id: str) -> dict | None:
        with self.lock:
            job = self.jobs.get(job_id)
            if job is None:
                return None
            if job["status"] == "running":
                job["cancel_event"].set()
                active = list(job["active"])
                for _, token in active:
                    token.cancel()
            snap = self._public_job(job)
        return snap

    def cancel_paper(self, paper_id: str) -> None:
        """Cancel pending timers/tokens and running jobs for a paper (before delete)."""
        with self.lock:
            for job in self.jobs.values():
                if job["paper_id"] == paper_id and job["status"] == "running":
                    job["cancel_event"].set()
                    for _, token in list(job["active"]):
                        token.cancel()
        try:
            rows = dbm.get_segments(paper_id, include_hidden=True)
            for seg in rows:
                self.cancel_segment(seg["id"])
        except Exception:
            pass

    # ---------------------------------------------------------------- recovery
    def recover_stale(self) -> None:
        """Recover segments left in `translating` by a previous process."""
        now = dbm.utcnow()
        with dbm.db() as conn:
            conn.execute(
                "UPDATE segments SET sync_state = CASE "
                "WHEN sync_target='en' THEN 'zh_to_en' "
                "WHEN sync_target='zh' THEN 'en_to_zh' "
                "ELSE 'untranslated' END, error=NULL, updated_at=? "
                "WHERE sync_state='translating'",
                (now,),
            )


def sse_payload_for_hello(paper_id: str) -> dict:
    return {"type": "hello", "paper_id": paper_id}
