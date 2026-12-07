"""Module A - Read Memory.

Stores what the user has read, and decides whether a re-encountered answer is
(a) an already-read, unchanged answer -> folded/隐藏;
(b) an already-read answer with a *cosmetic* edit -> still folded, recorded;
(c) an already-read answer with a *substantive* edit -> resurfaced into the feed.

The body used for fingerprinting is whatever text the caller can legitimately
obtain: the official search API's `ContentText`, or the full answer text the
Chrome extension reads from the page the user is already viewing.
"""
from __future__ import annotations

from dataclasses import dataclass

from .db import Database, now
from .fingerprint import (
    CHANGE_COSMETIC,
    CHANGE_NONE,
    CHANGE_SUBSTANTIVE,
    ChangeReport,
    Fingerprint,
    compare,
    fingerprint,
)
from .quality import Answer


def summarize(text: str, limit: int = 120) -> str:
    clean = " ".join((text or "").split())
    return clean[:limit] + ("…" if len(clean) > limit else "")


@dataclass
class ReadOutcome:
    answer_id: str
    is_new: bool
    change: ChangeReport
    hidden: bool
    read_count: int


class ReadMemory:
    def __init__(self, db: Database, *, ratio_gate: float = 0.08, char_gate: int = 80):
        self.db = db
        self.ratio_gate = ratio_gate
        self.char_gate = char_gate

    # ------------------------------------------------------------------ write
    def record_read(self, answer: Answer, body: str | None = None,
                    source: str = "extension") -> ReadOutcome:
        text = body if body is not None else answer.excerpt
        fp = fingerprint(text)
        ts = now()
        row = self.db.query_one("SELECT * FROM read_answers WHERE answer_id = ?",
                                (answer.answer_id,))

        if row is None:
            self.db.execute(
                """INSERT INTO read_answers(
                    answer_id, question_id, question_title, author, author_url,
                    first_read_at, last_read_at, read_count, content_sha256, raw_sha256,
                    simhash, char_len, token_count, url_count, number_count, summary,
                    normalized_body, last_checked_at, update_state, last_change_kind,
                    hidden, source)
                   VALUES(?,?,?,?,?,?,?,1,?,?,?,?,?,?,?,?,?,?, 'read','none',1,?)""",
                (answer.answer_id, answer.question_id, answer.title, answer.author,
                 answer.url, ts, ts, fp.sha256, fp.raw_sha256, str(fp.simhash),
                 fp.char_len, fp.token_count, fp.url_count, fp.number_count,
                 summarize(answer.excerpt or text), fp.normalized, ts, source),
            )
            self._snapshot(answer.answer_id, fp, CHANGE_NONE, 1.0, 0, "首次阅读")
            return ReadOutcome(answer.answer_id, True,
                               ChangeReport(CHANGE_NONE, 1.0, 0, 0, 0, "首次阅读"),
                               hidden=True, read_count=1)

        old = self._fingerprint_from_row(row)
        change = compare(old, fp, ratio_gate=self.ratio_gate, char_gate=self.char_gate)

        if change.kind == CHANGE_SUBSTANTIVE:
            self.db.execute(
                """UPDATE read_answers SET last_read_at=?, read_count=read_count+1,
                   content_sha256=?, raw_sha256=?, simhash=?, char_len=?, token_count=?,
                   url_count=?, number_count=?, normalized_body=?, summary=?,
                   last_checked_at=?, update_state='resurfaced', last_change_kind=?,
                   last_change_ratio=?, last_change_reason=?, hidden=0,
                   manually_restored=0
                   WHERE answer_id=?""",
                (ts, fp.sha256, fp.raw_sha256, str(fp.simhash), fp.char_len,
                 fp.token_count, fp.url_count, fp.number_count, fp.normalized,
                 summarize(answer.excerpt or text), ts, change.kind, change.similarity,
                 change.reason, answer.answer_id),
            )
        else:
            self.db.execute(
                """UPDATE read_answers SET last_read_at=?, read_count=read_count+1,
                   last_checked_at=?, last_change_kind=?, last_change_ratio=?,
                   last_change_reason=?, raw_sha256=?
                   WHERE answer_id=?""",
                (ts, ts, change.kind, change.similarity, change.reason,
                 fp.raw_sha256, answer.answer_id),
            )
        self._snapshot(answer.answer_id, fp, change.kind, change.similarity,
                       change.char_delta, change.reason)
        hidden = self.db.query_one(
            "SELECT hidden FROM read_answers WHERE answer_id=?", (answer.answer_id,))
        return ReadOutcome(answer.answer_id, False, change,
                           bool(hidden["hidden"]) if hidden else True,
                           int(row["read_count"]) + 1)

    def check_update(self, answer_id: str, body: str) -> ChangeReport | None:
        """Poll an already-read answer for edits without bumping read counters."""
        row = self.db.query_one("SELECT * FROM read_answers WHERE answer_id = ?",
                                (answer_id,))
        if row is None:
            return None
        old = self._fingerprint_from_row(row)
        new = fingerprint(body)
        change = compare(old, new, ratio_gate=self.ratio_gate, char_gate=self.char_gate)
        ts = now()
        if change.kind == CHANGE_SUBSTANTIVE:
            self.db.execute(
                """UPDATE read_answers SET content_sha256=?, raw_sha256=?, simhash=?,
                   char_len=?, token_count=?, url_count=?, number_count=?,
                   normalized_body=?, last_checked_at=?, update_state='resurfaced',
                   last_change_kind=?, last_change_ratio=?, last_change_reason=?,
                   hidden=0 WHERE answer_id=?""",
                (new.sha256, new.raw_sha256, str(new.simhash), new.char_len,
                 new.token_count, new.url_count, new.number_count, new.normalized,
                 ts, change.kind, change.similarity, change.reason, answer_id),
            )
        else:
            self.db.execute(
                """UPDATE read_answers SET last_checked_at=?, last_change_kind=?,
                   last_change_ratio=?, last_change_reason=?, raw_sha256=?
                   WHERE answer_id=?""",
                (ts, change.kind, change.similarity, change.reason,
                 new.raw_sha256, answer_id),
            )
        self._snapshot(answer_id, new, change.kind, change.similarity,
                       change.char_delta, change.reason)
        return change

    def restore(self, answer_id: str) -> bool:
        cur = self.db.execute(
            "UPDATE read_answers SET hidden=0, manually_restored=1 WHERE answer_id=?",
            (answer_id,))
        return cur.rowcount > 0

    def rehide(self, answer_id: str) -> bool:
        cur = self.db.execute(
            "UPDATE read_answers SET hidden=1, manually_restored=0, "
            "update_state='read', last_change_kind='none' WHERE answer_id=?",
            (answer_id,))
        return cur.rowcount > 0

    def forget(self, answer_id: str) -> bool:
        cur = self.db.execute("DELETE FROM read_answers WHERE answer_id=?", (answer_id,))
        self.db.execute("DELETE FROM answer_snapshots WHERE answer_id=?", (answer_id,))
        return cur.rowcount > 0

    def clear(self) -> int:
        n = self.db.query_one("SELECT COUNT(*) c FROM read_answers")
        self.db.execute("DELETE FROM read_answers")
        self.db.execute("DELETE FROM answer_snapshots")
        return int(n["c"]) if n else 0

    # ------------------------------------------------------------------- read
    def get(self, answer_id: str) -> dict | None:
        return self.db.query_one("SELECT * FROM read_answers WHERE answer_id=?", (answer_id,))

    def is_read(self, answer_id: str) -> bool:
        return self.get(answer_id) is not None

    def should_fold(self, answer_id: str) -> bool:
        """True when we know it and it carries no substantive update."""
        row = self.get(answer_id)
        if not row:
            return False
        return bool(row["hidden"]) and not bool(row["manually_restored"])

    def list(self, *, include_hidden: bool = True, limit: int = 200,
             offset: int = 0) -> list[dict]:
        sql = "SELECT * FROM read_answers"
        if not include_hidden:
            sql += " WHERE hidden = 0"
        sql += " ORDER BY last_read_at DESC LIMIT ? OFFSET ?"
        rows = self.db.query(sql, (limit, offset))
        for r in rows:
            r.pop("normalized_body", None)
        return rows

    def stats(self) -> dict:
        row = self.db.query_one(
            """SELECT COUNT(*) total,
                      SUM(CASE WHEN update_state='resurfaced' THEN 1 ELSE 0 END) resurfaced,
                      SUM(CASE WHEN last_change_kind='cosmetic' THEN 1 ELSE 0 END) cosmetic,
                      SUM(CASE WHEN hidden=1 THEN 1 ELSE 0 END) folded,
                      SUM(CASE WHEN manually_restored=1 THEN 1 ELSE 0 END) restored,
                      COUNT(DISTINCT question_id) topics
               FROM read_answers""")
        return {k: (int(v) if v is not None else 0) for k, v in (row or {}).items()}

    def corpus_for(self, question_id: str, limit: int = 40) -> list[str]:
        rows = self.db.query(
            "SELECT normalized_body FROM read_answers WHERE question_id=? "
            "AND normalized_body IS NOT NULL ORDER BY last_read_at DESC LIMIT ?",
            (question_id, limit))
        return [r["normalized_body"] for r in rows]

    def coverage(self, question_id: str, total_answers: int) -> float:
        if total_answers <= 0:
            return 0.0
        row = self.db.query_one(
            "SELECT COUNT(*) c FROM read_answers WHERE question_id=?", (question_id,))
        return min(1.0, (int(row["c"]) if row else 0) / total_answers)

    # ------------------------------------------------------------------ utils
    def _snapshot(self, answer_id: str, fp: Fingerprint, kind: str, sim: float,
                  delta: int, reason: str) -> None:
        self.db.execute(
            "INSERT INTO answer_snapshots(answer_id, checked_at, content_sha256,"
            " change_kind, similarity, char_delta, reason) VALUES(?,?,?,?,?,?,?)",
            (answer_id, now(), fp.sha256, kind, round(sim, 4), delta, reason))

    @staticmethod
    def _fingerprint_from_row(row: dict) -> Fingerprint:
        return Fingerprint(
            sha256=row["content_sha256"], raw_sha256=row.get("raw_sha256") or "",
            simhash=int(row["simhash"] or 0), char_len=int(row["char_len"] or 0),
            token_count=int(row["token_count"] or 0), url_count=int(row["url_count"] or 0),
            number_count=int(row["number_count"] or 0),
            normalized=row.get("normalized_body") or "",
        )
