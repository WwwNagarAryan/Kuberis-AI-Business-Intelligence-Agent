"""Run compiled queries on a locked-down DuckDB connection.

After the session's table is loaded, the connection is locked: no file or network
access, no extensions, memory and thread limits, no spill to disk, and the
configuration itself can't be changed afterwards. Each query runs in a worker
thread with a 5-second timeout that interrupts DuckDB. Only a single SELECT is
accepted. DuckDB's own docs say these settings don't replace an OS sandbox, so
the model still never writes SQL (see compiler.py).
"""
from __future__ import annotations

import concurrent.futures
import threading
from dataclasses import dataclass, field
from typing import Any

import sqlglot
from sqlglot import exp

from kuberis.values import json_safe

LOCK_SETTINGS = [
    ("enable_external_access", "false"),  # no files, URLs or ATTACH of files
    ("autoload_known_extensions", "false"),  # no extension loads behind the scenes
    ("autoinstall_known_extensions", "false"),  # no downloads
    ("allow_community_extensions", "false"),  # no third-party extensions
    ("memory_limit", "'512MB'"),  # caps a runaway query's memory
    ("threads", "2"),  # leaves CPU for the web server
    ("max_temp_directory_size", "'0B'"),  # no spilling to disk
    ("lock_configuration", "true"),  # none of the above can be changed later
]
TIMEOUT_S = 5.0


class QueryRejected(ValueError):
    """Not a single SELECT statement."""


class QueryTimeout(TimeoutError):
    """The query ran past the time limit and was interrupted."""


@dataclass
class RunResult:
    columns: list[str]
    rows: list[list[Any]]
    rows_used: int | None = None
    nulls_skipped: int | None = None
    sql: str = ""
    params: list[Any] = field(default_factory=list)

    def table(self) -> dict:
        return {"columns": self.columns, "rows": self.rows}


def lock(con) -> None:
    for name, value in LOCK_SETTINGS:
        con.execute(f"SET {name} = {value}")


class LockedRunner:
    """One per session: owns the session's DuckDB connection after the table is loaded."""

    def __init__(self, con, timeout_s: float = TIMEOUT_S):
        self.con = con
        self.timeout_s = timeout_s
        self._lock = threading.Lock()
        lock(con)

    @staticmethod
    def check_select(sql: str) -> None:
        try:
            statements = sqlglot.parse(sql, read="duckdb")
        except sqlglot.errors.ParseError as e:
            raise QueryRejected(f"could not parse: {e}") from e
        if len(statements) != 1 or not isinstance(statements[0], exp.Select):
            raise QueryRejected("only a single SELECT is allowed")

    @staticmethod
    def _execute(cur, sql: str, params: list[Any]):
        res = cur.execute(sql, params)
        cols = [d[0] for d in res.description]
        return cols, [list(r) for r in res.fetchall()]

    def run(self, sql: str, params: list[Any] | None = None) -> tuple[list[str], list[list[Any]]]:
        self.check_select(sql)
        params = list(params or [])
        with self._lock:
            # A cursor is its own DuckDB connection object, so the interrupt must go to
            # the cursor that runs the query, not to the parent connection.
            cur = self.con.cursor()
            pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
            future = pool.submit(self._execute, cur, sql, params)
            try:
                return future.result(timeout=self.timeout_s)
            except concurrent.futures.TimeoutError:
                cur.interrupt()
                try:
                    future.result(timeout=self.timeout_s)
                except Exception:  # noqa: BLE001 - the interrupt error is expected
                    pass
                raise QueryTimeout(f"query stopped after {self.timeout_s:g} s") from None
            finally:
                pool.shutdown(wait=False)
                if future.done():
                    cur.close()

    def run_compiled(self, compiled) -> RunResult:
        cols, rows = self.run(compiled.sql, compiled.params)
        _, stats = self.run(compiled.stats_sql, compiled.stats_params)
        rows_used, nulls = stats[0]
        return RunResult(cols, [[json_safe(v) for v in r] for r in rows], int(rows_used), int(nulls or 0),
                         compiled.sql, compiled.params)
