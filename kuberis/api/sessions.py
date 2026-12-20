"""Session store: each uploaded table lives on disk for 24 hours of no use.

Layout under DATA_DIR/<session_id>/:
    data.parquet   the typed table, written by DuckDB before the connection is locked
    metrics.yaml   the metrics layer (draft, then confirmed or edited)
    profile.json   the column profile
    meta.json      file name, load report, created time; its mtime is the last use

A session that is in memory answers straight away. After a restart it is rebuilt
from its folder on first use. If data.parquet is gone (expired, or Render wiped the
disk), the caller gets SessionExpired and the page re-sends the file.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any

from kuberis.data.loader import TABLE, load
from kuberis.data.profile import profile as build_profile
from kuberis.plan.runner import LockedRunner
from kuberis.semantic.model import MetricsLayer

TTL_S = 24 * 3600
CLEANUP_EVERY_S = 3600
SESSION_ID = re.compile(r"^[0-9a-f]{32}$")


class SessionNotFound(KeyError):
    """The id is not a session id at all."""


class SessionExpired(LookupError):
    """The id looks right but its files are gone: re-send the file."""


@dataclass
class Session:
    id: str
    runner: LockedRunner
    layer: MetricsLayer
    profile: dict[str, Any]
    meta: dict[str, Any]

    @property
    def types(self) -> dict[str, str]:
        return {c["name"]: c["type"] for c in self.profile["columns"]}


def _sql_str(path: str) -> str:
    return "'" + path.replace("'", "''") + "'"


class SessionStore:
    def __init__(self, data_dir: str, ttl_s: float = TTL_S, cleanup_every_s: float = CLEANUP_EVERY_S):
        self.data_dir = os.path.abspath(data_dir)
        self.ttl_s, self.cleanup_every_s = ttl_s, cleanup_every_s
        os.makedirs(self.data_dir, exist_ok=True)
        self._live: dict[str, Session] = {}
        self._lock = threading.Lock()
        self._last_cleanup = 0.0

    # --- paths ----------------------------------------------------------------
    def _dir(self, sid: str) -> str:
        if not SESSION_ID.match(sid or ""):
            raise SessionNotFound(sid)
        return os.path.join(self.data_dir, sid)

    # --- create ---------------------------------------------------------------
    def create(self, raw: bytes, filename: str, draft_layer) -> Session:
        """Load the upload, save it to disk, then lock the connection
        (LockedRunner locks it; the Parquet copy must come first). draft_layer(profile) -> MetricsLayer."""
        con, table, report = load(raw, filename)
        prof = build_profile(con, table, report)
        layer = draft_layer(prof)
        sid = uuid.uuid4().hex
        folder = self._dir(sid)
        os.makedirs(folder)
        try:
            con.execute(f'COPY "{TABLE}" TO {_sql_str(os.path.join(folder, "data.parquet"))} (FORMAT parquet)')
            layer.save(os.path.join(folder, "metrics.yaml"))
            meta = {"filename": os.path.basename(filename or ""), "created": time.time(),
                    "load_report": report.to_dict()}
            self._write_json(os.path.join(folder, "profile.json"), prof)
            self._write_json(os.path.join(folder, "meta.json"), meta)
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
            con.close()
            raise
        s = Session(sid, LockedRunner(con), layer, prof, meta)
        with self._lock:
            self._live[sid] = s
        return s

    # --- get ------------------------------------------------------------------
    def get(self, sid: str) -> Session:
        folder = self._dir(sid)
        parquet = os.path.join(folder, "data.parquet")
        if not os.path.exists(parquet):
            self.drop(sid)
            raise SessionExpired(sid)
        with self._lock:
            s = self._live.get(sid)
        if s is None:
            s = self._restore(sid, folder, parquet)
        self.touch(sid)
        return s

    def _restore(self, sid: str, folder: str, parquet: str) -> Session:
        import duckdb

        try:
            layer = MetricsLayer.load(os.path.join(folder, "metrics.yaml"))
            prof = self._read_json(os.path.join(folder, "profile.json"))
            meta = self._read_json(os.path.join(folder, "meta.json"))
            con = duckdb.connect()
            con.execute(f'CREATE TABLE "{TABLE}" AS SELECT * FROM read_parquet({_sql_str(parquet)})')
        except (OSError, ValueError, duckdb.Error) as exc:
            raise SessionExpired(sid) from exc
        s = Session(sid, LockedRunner(con), layer, prof, meta)
        with self._lock:
            s = self._live.setdefault(sid, s)
        return s

    def save_layer(self, s: Session, layer: MetricsLayer) -> None:
        layer.save(os.path.join(self._dir(s.id), "metrics.yaml"))
        s.layer = layer

    def touch(self, sid: str) -> None:
        try:
            os.utime(os.path.join(self._dir(sid), "meta.json"))
        except OSError:
            pass

    def expires_at(self, sid: str) -> float:
        return os.path.getmtime(os.path.join(self._dir(sid), "meta.json")) + self.ttl_s

    # --- forget and clean up ------------------------------------------------------
    def drop(self, sid: str) -> None:
        with self._lock:
            s = self._live.pop(sid, None)
        if s is not None:
            try:
                s.runner.con.close()
            except Exception:  # noqa: BLE001 - closing a dead connection is not an error
                pass

    def forget_all(self) -> None:
        """Drop every in-memory session (what a restart does). Files stay."""
        for sid in list(self._live):
            self.drop(sid)

    def cleanup(self, now: float | None = None) -> list[str]:
        """Delete sessions unused for ttl_s. Returns the ids removed."""
        now = time.time() if now is None else now
        self._last_cleanup = now
        removed = []
        for name in os.listdir(self.data_dir):
            if not SESSION_ID.match(name):
                continue
            folder = os.path.join(self.data_dir, name)
            meta = os.path.join(folder, "meta.json")
            try:
                last = os.path.getmtime(meta)
            except OSError:
                last = os.path.getmtime(folder)
            if now - last > self.ttl_s:
                self.drop(name)
                shutil.rmtree(folder, ignore_errors=True)
                removed.append(name)
        return removed

    def maybe_cleanup(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        if now - self._last_cleanup >= self.cleanup_every_s:
            self.cleanup(now)

    # --- json helpers -----------------------------------------------------------
    @staticmethod
    def _write_json(path: str, data: Any) -> None:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, default=str)

    @staticmethod
    def _read_json(path: str) -> Any:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
