"""SQLite storage: tickets, decisions, reviews, notifications, audit log, processed messages.

Why a database at all (v3/v4)? Three reasons that matter in production:
  1. Audit: months later, "why did this ticket go to me?" must have an answer.
  2. Idempotency: Microsoft Graph may deliver the same notification twice; we must
     process each mail exactly once (processed_messages has a UNIQUE key).
  3. Human-in-the-loop: pending reviews survive a restart.
SQLite is part of Python, needs no server, and is enough for one team.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    id TEXT PRIMARY KEY, created TEXT, source TEXT, title TEXT, body TEXT, language TEXT,
    severity TEXT, customer_id TEXT, customer_tier TEXT, category TEXT, secondary_category TEXT,
    complexity_level TEXT, category_confidence REAL, classifier TEXT, summary TEXT,
    status TEXT, assignee TEXT
);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id TEXT, created TEXT, strategy TEXT,
    engineer_id TEXT, total REAL, needs_review INTEGER, note TEXT, detail TEXT
);
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id TEXT, created TEXT, action TEXT,
    engineer_id TEXT, actor TEXT, note TEXT
);
CREATE TABLE IF NOT EXISTS agent_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id TEXT, created TEXT, proposal TEXT, trace TEXT,
    input_tokens INTEGER, output_tokens INTEGER
);
CREATE TABLE IF NOT EXISTS notifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ticket_id TEXT, created TEXT, mode TEXT,
    to_address TEXT, cc TEXT, subject TEXT, body TEXT
);
CREATE TABLE IF NOT EXISTS audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT, created TEXT, actor TEXT, action TEXT, ticket_id TEXT, detail TEXT
);
CREATE TABLE IF NOT EXISTS processed_messages (
    message_id TEXT PRIMARY KEY, created TEXT, ticket_id TEXT
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str | Path = ":memory:") -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.Lock()  # web requests may arrive on several threads
        with self._lock:
            self._db.executescript(SCHEMA)

    def _exec(self, sql: str, args: tuple = ()) -> sqlite3.Cursor:
        with self._lock:
            cur = self._db.execute(sql, args)
            self._db.commit()
            return cur

    def _all(self, sql: str, args: tuple = ()) -> list[dict[str, Any]]:
        with self._lock:
            return [dict(r) for r in self._db.execute(sql, args).fetchall()]

    # ---------------------------------------------------------------- tickets
    def save_ticket(self, row: dict[str, Any]) -> None:
        cols = ["id", "created", "source", "title", "body", "language", "severity", "customer_id", "customer_tier",
                "category", "secondary_category", "complexity_level", "category_confidence", "classifier", "summary",
                "status", "assignee"]
        row = {"created": _now(), **row}
        self._exec(f"INSERT OR REPLACE INTO tickets ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                   tuple(row.get(c) for c in cols))

    def update_ticket(self, ticket_id: str, **fields: Any) -> None:
        sets = ", ".join(f"{k} = ?" for k in fields)
        self._exec(f"UPDATE tickets SET {sets} WHERE id = ?", (*fields.values(), ticket_id))

    def ticket(self, ticket_id: str) -> Optional[dict[str, Any]]:
        rows = self._all("SELECT * FROM tickets WHERE id = ?", (ticket_id,))
        return rows[0] if rows else None

    def tickets(self, status: Optional[str] = None, limit: int = 100) -> list[dict[str, Any]]:
        if status:
            return self._all("SELECT * FROM tickets WHERE status = ? ORDER BY rowid DESC LIMIT ?", (status, limit))
        return self._all("SELECT * FROM tickets ORDER BY rowid DESC LIMIT ?", (limit,))

    def recent_customer_tickets(self, customer_id: str, limit: int = 20) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM tickets WHERE customer_id = ? ORDER BY rowid DESC LIMIT ?", (customer_id, limit))

    # ---------------------------------------------------------------- the rest
    def save_decision(self, ticket_id: str, strategy: str, engineer_id: Optional[str], total: Optional[float],
                      needs_review: bool, note: str, detail: dict) -> None:
        self._exec("INSERT INTO decisions (ticket_id, created, strategy, engineer_id, total, needs_review, note, detail) "
                   "VALUES (?,?,?,?,?,?,?,?)",
                   (ticket_id, _now(), strategy, engineer_id, total, int(needs_review), note, json.dumps(detail, ensure_ascii=False)))

    def decisions(self, ticket_id: str) -> list[dict[str, Any]]:
        rows = self._all("SELECT * FROM decisions WHERE ticket_id = ? ORDER BY id", (ticket_id,))
        for r in rows:
            r["detail"] = json.loads(r["detail"] or "{}")
        return rows

    def save_review(self, ticket_id: str, action: str, engineer_id: Optional[str], actor: str, note: str = "") -> None:
        self._exec("INSERT INTO reviews (ticket_id, created, action, engineer_id, actor, note) VALUES (?,?,?,?,?,?)",
                   (ticket_id, _now(), action, engineer_id, actor, note))

    def reviews(self, ticket_id: str) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM reviews WHERE ticket_id = ? ORDER BY id", (ticket_id,))

    def save_agent_run(self, ticket_id: str, proposal: dict, trace: list, tin: int, tout: int) -> None:
        self._exec("INSERT INTO agent_runs (ticket_id, created, proposal, trace, input_tokens, output_tokens) VALUES (?,?,?,?,?,?)",
                   (ticket_id, _now(), json.dumps(proposal, ensure_ascii=False), json.dumps(trace, ensure_ascii=False), tin, tout))

    def agent_runs(self, ticket_id: str) -> list[dict[str, Any]]:
        rows = self._all("SELECT * FROM agent_runs WHERE ticket_id = ? ORDER BY id", (ticket_id,))
        for r in rows:
            r["proposal"], r["trace"] = json.loads(r["proposal"]), json.loads(r["trace"])
        return rows

    def save_notification(self, ticket_id: str, mode: str, to: str, cc: Optional[str], subject: str, body: str) -> None:
        self._exec("INSERT INTO notifications (ticket_id, created, mode, to_address, cc, subject, body) VALUES (?,?,?,?,?,?,?)",
                   (ticket_id, _now(), mode, to, cc, subject, body))

    def notifications(self, ticket_id: Optional[str] = None, limit: int = 50) -> list[dict[str, Any]]:
        if ticket_id:
            return self._all("SELECT * FROM notifications WHERE ticket_id = ? ORDER BY id DESC", (ticket_id,))
        return self._all("SELECT * FROM notifications ORDER BY id DESC LIMIT ?", (limit,))

    def audit(self, actor: str, action: str, ticket_id: Optional[str] = None, detail: str = "") -> None:
        self._exec("INSERT INTO audit (created, actor, action, ticket_id, detail) VALUES (?,?,?,?,?)",
                   (_now(), actor, action, ticket_id, detail))

    def audit_log(self, limit: int = 200) -> list[dict[str, Any]]:
        return self._all("SELECT * FROM audit ORDER BY id DESC LIMIT ?", (limit,))

    def mark_processed(self, message_id: str, ticket_id: str) -> bool:
        """True the first time a message id is seen, False for duplicates (idempotency)."""
        try:
            self._exec("INSERT INTO processed_messages (message_id, created, ticket_id) VALUES (?,?,?)", (message_id, _now(), ticket_id))
            return True
        except sqlite3.IntegrityError:
            return False
