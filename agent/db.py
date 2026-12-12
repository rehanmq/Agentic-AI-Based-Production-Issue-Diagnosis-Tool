from typing import Any
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from common.config import settings

Pool = ConnectionPool[Any]


def make_pool() -> Pool:
    return ConnectionPool(settings().dsn, min_size=1, max_size=12, timeout=6, open=False,
        kwargs={"row_factory": dict_row, "autocommit": True, "prepare_threshold": 0,
                "application_name": "sr_investigator", "options": "-c statement_timeout=15000"})
