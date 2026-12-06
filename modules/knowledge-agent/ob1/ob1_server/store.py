"""Postgres access (schema ob1). One short connection per call: low traffic,
peer authentication over the Unix socket, nothing to pool."""

from __future__ import annotations

import hashlib
import re
import uuid
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
from typing import Any

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .config import config
from .llm import embed_document, embed_query, vector_literal


@contextmanager
def connect():
    with psycopg.connect(config().dsn, row_factory=dict_row, autocommit=True) as conn:
        conn.execute("SET search_path = ob1, public")
        yield conn


def fingerprint(content: str) -> str:
    """Upstream's dedup key: sha256 of the lowercased, whitespace-collapsed text."""
    return hashlib.sha256(re.sub(r"\s+", " ", content.strip().lower()).encode()).hexdigest()


def _jsonable(v: Any) -> Any:
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, Decimal):
        return float(v)
    return v


def _row(r: dict[str, Any]) -> dict[str, Any]:
    return {k: _jsonable(v) for k, v in r.items()}


# --- thoughts ---------------------------------------------------------------


def upsert_thought(content: str, kind: str, subject: str | None, metadata: dict[str, Any]) -> dict[str, Any]:
    emb = vector_literal(embed_document(f"{subject}\n\n{content}" if subject else content))
    with connect() as conn:
        row = conn.execute(
            """
            INSERT INTO thoughts (content, embedding, kind, subject, metadata, content_fingerprint)
            VALUES (%s, %s::vector, %s, %s, %s, %s)
            ON CONFLICT (content_fingerprint) WHERE content_fingerprint IS NOT NULL
            DO UPDATE SET metadata = thoughts.metadata || EXCLUDED.metadata, updated_at = now()
            RETURNING id, (xmax <> 0) AS deduplicated
            """,
            (content, emb, kind, subject, Jsonb(metadata), fingerprint(content)),
        ).fetchone()
    return {"id": str(row["id"]), "deduplicated": row["deduplicated"]}


def search_thoughts(query: str, limit: int, threshold: float, kind: str | None) -> list[dict[str, Any]]:
    emb = vector_literal(embed_query(query))
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT id, content, kind, subject, metadata, round(similarity::numeric, 3) AS similarity, created_at
            FROM match_thoughts(%s::vector, %s, %s)
            WHERE %s::text IS NULL OR kind = %s
            """,
            (emb, threshold, limit, kind, kind),
        ).fetchall()
    return [_row(r) for r in rows]


def list_thoughts(limit: int, kind: str | None, days: int | None, topic: str | None) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT id, content, kind, subject, metadata, created_at FROM thoughts
            WHERE (%(kind)s::text IS NULL OR kind = %(kind)s)
              AND (%(days)s::int IS NULL OR created_at > now() - make_interval(days => %(days)s))
              AND (%(topic)s::text IS NULL OR metadata->'topics' ? %(topic)s OR metadata->'tags' ? %(topic)s)
            ORDER BY created_at DESC LIMIT %(limit)s
            """,
            {"kind": kind, "days": days, "topic": topic, "limit": limit},
        ).fetchall()
    return [_row(r) for r in rows]


def thought_stats() -> dict[str, Any]:
    with connect() as conn:
        total = conn.execute("SELECT count(*) AS n FROM thoughts").fetchone()["n"]
        kinds = conn.execute("SELECT kind, count(*) AS n FROM thoughts GROUP BY kind ORDER BY n DESC").fetchall()
        topics = conn.execute(
            """
            SELECT t AS topic, count(*) AS n FROM thoughts,
              jsonb_array_elements_text(coalesce(metadata->'topics', metadata->'tags', '[]'::jsonb)) t
            GROUP BY t ORDER BY n DESC LIMIT 15
            """
        ).fetchall()
        people = conn.execute(
            """
            SELECT p AS person, count(*) AS n FROM thoughts,
              jsonb_array_elements_text(coalesce(metadata->'people', '[]'::jsonb)) p
            GROUP BY p ORDER BY n DESC LIMIT 15
            """
        ).fetchall()
        span = conn.execute("SELECT min(created_at) AS first, max(created_at) AS last FROM thoughts").fetchone()
    return {
        "total": total,
        "by_kind": {r["kind"]: r["n"] for r in kinds},
        "top_topics": {r["topic"]: r["n"] for r in topics},
        "top_people": {r["person"]: r["n"] for r in people},
        "first": span["first"].isoformat() if span["first"] else None,
        "last": span["last"].isoformat() if span["last"] else None,
    }


# --- sources ----------------------------------------------------------------


def lookup_source(canonical_url: str, record: bool) -> dict[str, Any] | None:
    with connect() as conn:
        if record:
            row = conn.execute(
                """
                UPDATE sources SET capture_count = capture_count + 1, last_seen = now()
                WHERE canonical_url = %s RETURNING *
                """,
                (canonical_url,),
            ).fetchone()
        else:
            row = conn.execute("SELECT * FROM sources WHERE canonical_url = %s", (canonical_url,)).fetchone()
    return _row(row) if row else None


def register_source(canonical_url: str, note_id: str | None, note_path: str | None, title: str | None) -> dict[str, Any]:
    with connect() as conn:
        row = conn.execute(
            """
            INSERT INTO sources (canonical_url, note_id, note_path, title) VALUES (%s, %s, %s, %s)
            ON CONFLICT (canonical_url) DO UPDATE SET
              note_id = coalesce(EXCLUDED.note_id, sources.note_id),
              note_path = coalesce(EXCLUDED.note_path, sources.note_path),
              title = coalesce(EXCLUDED.title, sources.title),
              last_seen = now()
            RETURNING *
            """,
            (canonical_url, note_id, note_path, title),
        ).fetchone()
    return _row(row)


# --- proposals, outcomes, runs ----------------------------------------------


def add_proposal(uid: str, note_id: str | None, note_path: str | None, title: str, task_url: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO proposals (uid, note_id, note_path, title, task_url) VALUES (%s, %s, %s, %s, %s)",
            (uid, note_id, note_path, title, task_url),
        )


def open_proposals() -> list[dict[str, Any]]:
    return list_proposals("open")


def list_proposals(state: str) -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM proposals WHERE state = %s ORDER BY created_at", (state,)).fetchall()
    return [_row(r) for r in rows]


def review(days: int) -> dict[str, Any]:
    """Patterns for the weekly review: what came in, what recurs, what I ignore."""
    period = {"days": days}
    with connect() as conn:
        q = lambda sql, params=period: conn.execute(sql, params).fetchall()  # noqa: E731
        by_kind = q(
            """SELECT kind, count(*) AS n FROM thoughts
               WHERE created_at > now() - make_interval(days => %(days)s) GROUP BY kind ORDER BY n DESC"""
        )
        topics = q(
            """SELECT t AS topic, count(*) AS n FROM thoughts,
                 jsonb_array_elements_text(coalesce(metadata->'tags', metadata->'topics', '[]'::jsonb)) t
               WHERE created_at > now() - make_interval(days => %(days)s)
               GROUP BY t HAVING count(*) >= 2 ORDER BY n DESC LIMIT 15"""
        )
        recurring = q(
            """SELECT t AS topic, count(DISTINCT date_trunc('week', created_at)) AS weeks FROM thoughts,
                 jsonb_array_elements_text(coalesce(metadata->'tags', metadata->'topics', '[]'::jsonb)) t
               WHERE created_at > now() - interval '28 days'
               GROUP BY t HAVING count(DISTINCT date_trunc('week', created_at)) >= 2
               ORDER BY weeks DESC, t LIMIT 15""",
            {},
        )
        captures = q(
            """SELECT subject FROM thoughts WHERE kind = 'capture'
               AND created_at > now() - make_interval(days => %(days)s) ORDER BY created_at"""
        )
        proposed = q("SELECT count(*) AS n FROM proposals WHERE created_at > now() - make_interval(days => %(days)s)")
        closed = q(
            """SELECT accepted, count(*) AS n FROM outcomes
               WHERE at > now() - make_interval(days => %(days)s) GROUP BY accepted"""
        )
        rate = q("SELECT avg(accepted::int) AS r, count(*) AS n FROM outcomes", {})
        stale = q(
            """SELECT title, created_at FROM proposals
               WHERE state = 'open' AND created_at < now() - interval '7 days' ORDER BY created_at""",
            {},
        )
    outcome = {r["accepted"]: r["n"] for r in closed}
    return {
        "thoughts": sum(r["n"] for r in by_kind),
        "by_kind": {r["kind"]: r["n"] for r in by_kind},
        "topics": {r["topic"]: r["n"] for r in topics},
        "recurring_4w": {r["topic"]: f"{r['weeks']} weeks" for r in recurring},
        "captures": len(captures),
        "capture_titles": [r["subject"] for r in captures if r["subject"]],
        "proposed": proposed[0]["n"],
        "completed": outcome.get(True, 0),
        "deleted": outcome.get(False, 0),
        "acceptance_rate": f"{rate[0]['r'] * 100:.0f}% of {rate[0]['n']}" if rate[0]["n"] else "n/a",
        "stale_proposals": [_row(r) for r in stale],
    }


def close_proposal(uid: str, state: str) -> bool:
    """Mark completed/deleted and record the outcome. False if not open."""
    with connect() as conn, conn.transaction():
        row = conn.execute(
            """
            UPDATE proposals SET state = %s, closed_at = now()
            WHERE uid = %s AND state = 'open' RETURNING uid
            """,
            (state, uid),
        ).fetchone()
        if row is None:
            return False
        conn.execute(
            "INSERT INTO outcomes (proposal_id, kind, accepted) VALUES (%s, 'task', %s)",
            (uid, state == "completed"),
        )
    return True


def add_run(capture_id: str, stage: str, status: str, model: str | None, error: str | None, duration_ms: int | None) -> None:
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO runs (capture_id, stage, status, model, error, duration_ms)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (capture_id, stage, status, model, (error or "")[:2000] or None, duration_ms),
        )
