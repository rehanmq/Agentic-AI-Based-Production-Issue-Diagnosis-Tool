"""Run once per release with migration credentials isolated from serving roles."""
import os
from pathlib import Path
from typing import Any

from langgraph.checkpoint.postgres import PostgresSaver
from psycopg import sql
from psycopg.conninfo import conninfo_to_dict

from agent.db import make_pool
from agent.rag import seed


def provision(conn: Any, name: str) -> None:
    info = conninfo_to_dict(os.environ[name.upper() + "_URL"])
    if info["user"] != name:
        raise ValueError("Unexpected database role in DSN")
    if not conn.execute("SELECT 1 FROM pg_roles WHERE rolname=%s", (name,)).fetchone():
        conn.execute(sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
            sql.Identifier(name), sql.Literal(info["password"])))


if __name__ == "__main__":
    with make_pool() as pool, pool.connection() as conn:
        for role in ("checkout", "analyst"):
            provision(conn, role)
        conn.execute(Path("db/schema.sql").read_text(), prepare=False)
        PostgresSaver(conn).setup()
        with conn.transaction():
            seed(conn)
            conn.execute("GRANT USAGE ON SCHEMA public TO analyst")
            conn.execute("GRANT pg_read_all_stats TO analyst")
            conn.execute("GRANT SELECT ON app_logs, runbooks TO analyst")
            conn.execute("GRANT SELECT,INSERT ON deployments, node_events TO analyst")
            conn.execute("GRANT USAGE ON SEQUENCE deployments_id_seq, node_events_seq_seq TO analyst")
            conn.execute("GRANT SELECT,INSERT,UPDATE ON incidents TO analyst")
            conn.execute("""GRANT SELECT,INSERT,UPDATE,DELETE ON
                          checkpoints,checkpoint_blobs,checkpoint_writes TO analyst""")
