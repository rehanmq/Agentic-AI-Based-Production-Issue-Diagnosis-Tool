import json
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterator
from fastembed import TextEmbedding
from agent.db import Pool
from agent.evidence import Observation, now, observe


@lru_cache
def encoder() -> TextEmbedding:
    return TextEmbedding(model_name="BAAI/bge-small-en-v1.5", threads=2,
                         cache_dir=os.getenv("FASTEMBED_CACHE_PATH"),
                         local_files_only=os.getenv("HF_HUB_OFFLINE") == "1")


def sections(directory: Path) -> Iterator[tuple[str, str]]:
    for file in sorted(directory.glob("*.md")):
        for chunk in file.read_text(encoding="utf8").split("\n## ")[1:]:
            title, text = chunk.split("\n", 1)
            yield f"{file.stem} / {title.strip()}", text.strip()


def seed(conn: Any) -> None:
    docs = dict(sections(Path("runbooks")))
    if not docs:
        raise RuntimeError("No Markdown sections")
    vectors = encoder().embed([f"{name}\n{body}" for name, body in docs.items()])
    for (name, body), vector in zip(docs.items(), vectors, strict=True):
        conn.execute("""INSERT INTO runbooks VALUES (%s, %s, %s::vector)
            ON CONFLICT(section) DO UPDATE SET body=excluded.body, embedding=excluded.embedding""",
            (name, body, json.dumps(vector.tolist())))
    conn.execute("DELETE FROM runbooks WHERE NOT (section=ANY(%s))", (list(docs),))


def retrieve(pool: Pool, query: str) -> list[Observation]:
    vector = next(iter(encoder().query_embed(query)))
    lexical = " OR ".join(dict.fromkeys(re.findall(r"[a-zA-Z0-9_]{3,}", query.lower())))
    with pool.connection() as conn:
        rows = conn.execute("""WITH q AS (
            SELECT %s::vector AS v, websearch_to_tsquery('english', %s) AS terms)
            SELECT section, body, 1 - (embedding <=> q.v) AS cosine,
              ts_rank_cd(r.terms,q.terms,32) AS lexical
            FROM runbooks r CROSS JOIN q
            ORDER BY 0.8 * (1 - (embedding <=> q.v)) + 0.2 * ts_rank_cd(r.terms,q.terms,32)
            DESC, section LIMIT 3""", (json.dumps(vector.tolist()), lexical)).fetchall()
    return [observe("runbook", now(), **r) for r in rows]
