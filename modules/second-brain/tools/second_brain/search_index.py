"""Hybrid search over the vault: SQLite FTS5 (BM25) plus embeddings, merged by
reciprocal rank fusion. The index lives in the state dir, never in the vault.

Visibility is stored per note at refresh and filtered in the query, then
checked again on the live note for every result, so a note made personal
since the last refresh never reaches a work client."""

from __future__ import annotations

import hashlib
import re
import sqlite3
from pathlib import PurePosixPath
from typing import Any

import numpy as np

from . import access
from .common import INVALID, Config, ToolError

CHUNK = 900  # characters per chunk, split at paragraphs
RRF_K = 60
CANDIDATES = 50  # per ranking, before fusion
SCHEMA = """
create table if not exists notes(path text primary key, digest text, shared int, private int);
create table if not exists chunks(id integer primary key, path text, text text, emb blob);
create index if not exists chunks_path on chunks(path);
create virtual table if not exists fts using fts5(text, path unindexed, tokenize='porter unicode61');
"""


def _db(cfg: Config) -> sqlite3.Connection:
    cfg.state_dir.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(cfg.state_dir / "search.sqlite", timeout=30)
    con.execute("pragma journal_mode=wal")  # queries keep reading while a refresh writes
    con.executescript(SCHEMA)
    return con


def _chunks(rel: str, text: str) -> list[str]:
    body = re.sub(r"\A---\r?\n.*?\r?\n---\r?\n", "", text, flags=re.S)
    title = PurePosixPath(rel).stem
    parts, cur = [], ""
    for para in re.split(r"\n\s*\n", body):
        if cur and len(cur) + len(para) > CHUNK:
            parts.append(cur)
            cur = ""
        cur = f"{cur}\n\n{para}" if cur else para
    if cur.strip():
        parts.append(cur)
    return [f"{title}\n{p.strip()}" for p in parts] or [title]


def _forget(con: sqlite3.Connection, rel: str) -> None:
    con.execute("delete from chunks where path=?", (rel,))
    con.execute("delete from fts where path=?", (rel,))


def refresh(cfg: Config, embedder: Any | None) -> dict[str, int]:
    """Index new and changed notes, drop removed ones, update every note's visibility."""
    con = _db(cfg)
    try:
        known = dict(con.execute("select path, digest from notes"))
        seen: set[str] = set()
        changed = 0
        for path in sorted(cfg.vault_dir.rglob("*.md")):
            rel = path.relative_to(cfg.vault_dir).as_posix()
            if access.hidden(rel) or not path.is_file():
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            seen.add(rel)
            shared, private = access.note_access(text) == "shared", access.in_private(cfg, rel)
            # Visibility on every pass: an access change applies without re-embedding.
            con.execute(
                "insert into notes values(?, '', ?, ?) on conflict(path) do update set shared=?, private=?",
                (rel, shared, private, shared, private),
            )
            digest = hashlib.sha256(text.encode()).hexdigest()
            if known.get(rel) == digest:
                continue
            chunks = _chunks(rel, text)
            vecs: list[Any] = [None] * len(chunks)
            embedded = embedder is None  # no embedder configured: keyword-only is final
            if embedder is not None:
                try:
                    vecs, embedded = embedder.documents(chunks), True
                except ToolError:
                    pass  # keyword-index it now; the stale digest makes the next pass embed it
            _forget(con, rel)
            for chunk, vec in zip(chunks, vecs, strict=True):
                blob = np.asarray(vec, dtype=np.float32).tobytes() if vec is not None else None
                cur = con.execute("insert into chunks(path, text, emb) values(?,?,?)", (rel, chunk, blob))
                con.execute("insert into fts(rowid, text, path) values(?,?,?)", (cur.lastrowid, chunk, rel))
            if embedded:
                con.execute("update notes set digest=? where path=?", (digest, rel))
            changed += 1
        gone = set(known) - seen
        for rel in gone:
            con.execute("delete from notes where path=?", (rel,))
            _forget(con, rel)
        con.commit()
        return {"notes": len(seen), "changed": changed, "removed": len(gone)}
    finally:
        con.close()


def _fts_query(words: str) -> str:
    terms = re.findall(r"\w+", words.lower())
    if not terms:
        raise ToolError("empty query", code=INVALID)
    return " OR ".join(f'"{t}"*' for t in terms)


def _still_visible(cfg: Config, rel: str, scope: str) -> bool:
    try:
        text = (cfg.vault_dir / rel).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return False
    return access.visible(cfg, rel, text, scope)  # type: ignore[arg-type]


def query(
    cfg: Config, words: str, scope: str, embedder: Any | None, folder: str | None = None, limit: int = 10
) -> dict[str, Any]:
    if scope not in ("personal", "work"):
        raise ToolError("scope must be personal or work", code=INVALID)
    match = _fts_query(words)
    prefix = (folder.strip("/") + "/") if folder and folder.strip("/") else None
    allowed = "1" if scope == "personal" else "n.shared = 1 and n.private = 0"
    where = f"{allowed} and (?1 is null or substr(c.path, 1, length(?1)) = ?1)"
    con = _db(cfg)
    try:
        kw = con.execute(
            "select c.id, c.path, c.text from fts join chunks c on c.id = fts.rowid "
            f"join notes n on n.path = c.path where fts match ?2 and {where} order by bm25(fts) limit {CANDIDATES}",
            (prefix, match),
        ).fetchall()
        ranks = {cid: 1 / (RRF_K + i) for i, (cid, _, _) in enumerate(kw)}
        rows = {cid: (p, t) for cid, p, t in kw}
        mode = "keyword"
        if embedder is not None:
            try:
                q = np.asarray(embedder.query(words), dtype=np.float32)
            except ToolError:
                q = None
            if q is not None:
                mode = "hybrid"
                cand = con.execute(
                    f"select c.id, c.path, c.text, c.emb from chunks c join notes n on n.path = c.path "
                    f"where c.emb is not null and {where}",
                    (prefix,),
                ).fetchall()
                if cand:
                    m = np.stack([np.frombuffer(e, dtype=np.float32) for *_, e in cand])
                    sims = m @ q / (np.linalg.norm(m, axis=1) * (np.linalg.norm(q) or 1) + 1e-9)
                    for i, j in enumerate(np.argsort(-sims)[:CANDIDATES]):
                        cid, p, t, _ = cand[j]
                        ranks[cid] = ranks.get(cid, 0) + 1 / (RRF_K + i)
                        rows[cid] = (p, t)
    finally:
        con.close()
    best: dict[str, tuple[float, str]] = {}
    for cid, score in ranks.items():
        p, t = rows[cid]
        if p not in best or score > best[p][0]:
            best[p] = (score, t)
    results = []
    for p, (s, t) in sorted(best.items(), key=lambda kv: -kv[1][0]):
        if len(results) == limit:
            break
        if _still_visible(cfg, p, scope):
            results.append({"path": p, "score": round(s, 4), "snippet": t[:300]})
    return {"query": words, "mode": mode, "results": results}
