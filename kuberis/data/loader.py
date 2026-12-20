"""Typed loader: CSV / XLSX / XLS bytes -> a DuckDB table with real types.

Every upload is read as text first, then each column is converted only when at
least 95% of its non-empty cells parse the same way. Cells that don't parse,
and inf / nan / overflow values, become NULL and are counted in the LoadReport,
so nothing is dropped silently.

Conversions:
- numbers with thousands separators: "1,234,567" -> 1234567
- money: "$1,200", "₹2,500.50", "(1,200)" -> 1200, 2500.5, -1200
- percent: "15%" -> 0.15
- k / M suffix: "2.5k" -> 2500, only when every converted cell has a suffix
- dates: ISO (with or without time), DD-MM-YYYY, MM/DD/YYYY. A column that fits
  both day-first and month-first is ambiguous: it stays text, with a note.
Integer-looking text with leading zeros ("007") stays text, since it is a code.
"""
from __future__ import annotations

import io
import math
import os
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Callable

import pandas as pd

THRESHOLD = 0.95
TABLE = "data"
NA_STRINGS = ["", "NA", "N/A", "n/a", "NULL", "null", "None", "#N/A", "-"]
NONFINITE = {"inf", "+inf", "-inf", "infinity", "-infinity", "nan", "-nan"}

_CURRENCY = r"(?:\$|₹|€|£|rs\.?\s*|inr\s*|usd\s*)"
_NUM = r"(?:\d{1,3}(?:,\d{2,3})+|\d+)(?:\.\d+)?|\.\d+"
_SCI = r"(?:\d+(?:\.\d+)?|\.\d+)[eE][+-]?\d+"
RE_PLAIN = re.compile(rf"^[+-]?(?:{_SCI}|{_NUM})$")
RE_MONEY = re.compile(rf"^(?P<neg>-)?{_CURRENCY}(?P<num>{_NUM})$|^\(\s*{_CURRENCY}?(?P<pnum>{_NUM})\s*\)$", re.I)
RE_PERCENT = re.compile(rf"^(?P<num>[+-]?(?:{_NUM}))\s*%$")
RE_SUFFIX = re.compile(rf"^(?P<num>[+-]?(?:{_NUM}))\s*(?P<sfx>[kKmMbB])$")
SUFFIX = {"k": 1e3, "m": 1e6, "b": 1e9}

DATE_FORMATS = ["%d-%m-%Y", "%m-%d-%Y", "%d/%m/%Y", "%m/%d/%Y"]
RE_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}(?:[ T]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?$")


@dataclass
class ColumnReport:
    name: str
    original_name: str
    final_type: str
    conversion: str | None = None
    empty_cells: int = 0  # empty or NA in the file
    failed_cells: int = 0  # had text that didn't parse; set to NULL
    nonfinite_cells: int = 0  # inf, nan or overflow; set to NULL
    notes: list[str] = field(default_factory=list)


@dataclass
class LoadReport:
    filename: str
    file_type: str
    encoding: str | None
    rows: int
    columns: list[ColumnReport]

    @property
    def bad_cells(self) -> int:
        return sum(c.failed_cells + c.nonfinite_cells for c in self.columns)

    def column(self, name: str) -> ColumnReport:
        return next(c for c in self.columns if c.name == name)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["bad_cells"] = self.bad_cells
        return d


# --- reading ---------------------------------------------------------------------

def sniff_encoding(raw: bytes) -> str:
    """UTF-8 if it decodes; else Windows-1252 (Western Excel exports) if it decodes;
    else charset-normalizer's best guess; else Latin-1, which never fails."""
    try:
        raw.decode("utf-8")
        return "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"
    except UnicodeDecodeError:
        pass
    # charset-normalizer alone reads short Latin-1 files as cp1250 ("São" -> "Săo").
    try:
        raw.decode("cp1252")
        return "cp1252"
    except UnicodeDecodeError:
        pass
    from charset_normalizer import from_bytes

    best = from_bytes(raw).best()
    return best.encoding if best is not None else "latin-1"


def _read_frame(raw: bytes, filename: str) -> tuple[pd.DataFrame, str, str | None]:
    ext = os.path.splitext(filename.lower())[1]
    if ext in (".xlsx", ".xlsm"):
        return pd.read_excel(io.BytesIO(raw), engine="openpyxl", dtype=object), "xlsx", None
    if ext == ".xls":
        return pd.read_excel(io.BytesIO(raw), engine="xlrd", dtype=object), "xls", None
    encoding = sniff_encoding(raw)
    text = raw.decode(encoding)
    df = pd.read_csv(io.StringIO(text), dtype=str, keep_default_na=False, na_values=NA_STRINGS)
    return df, "csv", encoding


def _clean_names(cols: list[Any]) -> list[str]:
    out, seen = [], {}
    for i, c in enumerate(cols, start=1):
        name = "" if c is None or (isinstance(c, float) and math.isnan(c)) else str(c).strip()
        if not name or name.startswith("Unnamed:"):
            name = f"column_{i}"
        base, n = name, seen.get(name, 0)
        while name in seen:
            n += 1
            name = f"{base}_{n + 1}"
        seen[base] = n
        seen[name] = 0
        out.append(name)
    return out


# --- cell parsers: return a value, or raise ValueError ----------------------------

def _to_float(s: str) -> float:
    v = float(s.replace(",", ""))
    if math.isinf(v) or math.isnan(v):
        raise OverflowError
    return v


def parse_plain(s: str) -> float:
    if not RE_PLAIN.match(s):
        raise ValueError(s)
    return _to_float(s)


def parse_money(s: str) -> float:
    m = RE_MONEY.match(s)
    if not m:
        raise ValueError(s)
    if m.group("pnum"):
        return -_to_float(m.group("pnum"))
    v = _to_float(m.group("num"))
    return -v if m.group("neg") else v


def parse_percent(s: str) -> float:
    m = RE_PERCENT.match(s)
    if not m:
        raise ValueError(s)
    return _to_float(m.group("num")) / 100.0


def parse_suffix(s: str) -> float:
    m = RE_SUFFIX.match(s)
    if not m:
        raise ValueError(s)
    return _to_float(m.group("num")) * SUFFIX[m.group("sfx").lower()]


NUMBER_PARSERS: list[tuple[str, Callable[[str], float]]] = [
    ("number", parse_plain), ("money", parse_money), ("percent", parse_percent), ("suffix_k_m", parse_suffix),
]


# --- column conversion ------------------------------------------------------------

def _is_nonfinite_text(s: str) -> bool:
    return s.strip().lower() in NONFINITE


def _try_numeric(cells: pd.Series) -> tuple[str, pd.Series, int, int] | None:
    """Pick the number parser that fits >= 95% of cells. Returns (kind, values, failed, nonfinite)."""
    texts = [str(v).strip() for v in cells]
    n = len(texts)
    for kind, parser in NUMBER_PARSERS:
        values, failed, nonfinite, matched = [], 0, 0, 0
        for t in texts:
            if _is_nonfinite_text(t):
                values.append(None)
                nonfinite += 1
                continue
            try:
                values.append(parser(t))
                matched += 1
            except OverflowError:  # parsed, but too large (1e400) or inf
                values.append(None)
                nonfinite += 1
                matched += 1
            except ValueError:
                values.append(None)
                failed += 1
        if n and matched > 0 and (matched + nonfinite) / n >= THRESHOLD and (matched / n) >= 0.5:
            return kind, pd.Series(values, index=cells.index, dtype="float64"), failed, nonfinite
    return None


def _try_dates(cells: pd.Series) -> tuple[str, pd.Series, int, str | None] | None:
    """Returns (format, values, failed, note) or None. Ambiguous day/month -> None plus a note."""
    texts = pd.Series([str(v).strip() for v in cells], index=cells.index)
    n = len(texts)
    iso_ok = texts.str.match(RE_ISO)
    if iso_ok.mean() >= THRESHOLD:
        parsed = pd.to_datetime(texts.where(iso_ok), errors="coerce", format="ISO8601")
        failed = int(parsed.isna().sum())
        return "date:ISO", parsed, failed, None
    fits = {}
    for fmt in DATE_FORMATS:
        parsed = pd.to_datetime(texts, format=fmt, errors="coerce")
        if parsed.notna().sum() / n >= THRESHOLD:
            fits[fmt] = parsed
    if not fits:
        return None
    seps = {fmt[2] for fmt in fits}
    if len(fits) > 1 and len(seps) == 1:
        return "ambiguous", texts, 0, f"dates fit both {' and '.join(sorted(fits))}; kept as text"
    fmt = next(iter(fits))
    parsed = fits[fmt]
    return f"date:{fmt}", parsed, int(parsed.isna().sum()), None


def _as_dates(values: pd.Series) -> pd.Series:
    """datetime64 with no time part -> Python dates, so DuckDB stores a DATE column."""
    return pd.Series([None if pd.isna(v) else v.date() for v in values], index=values.index, dtype=object)


def _convert_text_column(name: str, original: str, col: pd.Series) -> tuple[pd.Series, ColumnReport]:
    non_null = col.dropna()
    report = ColumnReport(name=name, original_name=original, final_type="VARCHAR", empty_cells=int(col.isna().sum()))
    if non_null.empty:
        report.notes.append("all cells empty")
        return col.astype("string"), report

    texts = non_null.astype(str).str.strip()
    if texts.str.fullmatch(r"0\d+").any() and texts.str.fullmatch(r"\d+").all():
        report.notes.append("leading zeros: kept as text (looks like a code)")
        return col.astype("string"), report

    numeric = _try_numeric(non_null)
    if numeric is not None:
        kind, values, failed, nonfinite = numeric
        full = pd.Series(float("nan"), index=col.index, dtype="float64")
        full.loc[values.index] = values
        report.conversion, report.failed_cells, report.nonfinite_cells = kind, failed, nonfinite
        finite = full.dropna()
        is_int = kind == "number" and not finite.empty and (finite == finite.round()).all() \
            and finite.abs().max() < 2 ** 53 and not texts.str.contains(r"[.eE]").any()
        if is_int:
            report.final_type = "BIGINT"
            return full.round().astype("Int64"), report
        report.final_type = "DOUBLE"
        return full, report

    dates = _try_dates(non_null)
    if dates is not None:
        fmt, values, failed, note = dates
        if fmt == "ambiguous":
            report.notes.append(note)
            return col.astype("string"), report
        full = pd.Series(pd.NaT, index=col.index, dtype="datetime64[us]")
        full.loc[values.index] = values.astype("datetime64[us]")
        report.conversion, report.failed_cells = fmt, failed
        has_time = (full.dropna().dt.normalize() != full.dropna()).any()
        report.final_type = "TIMESTAMP" if has_time else "DATE"
        return (full if has_time else _as_dates(full)), report

    return col.astype("string"), report


def _convert_typed_column(name: str, original: str, col: pd.Series) -> tuple[pd.Series, ColumnReport]:
    """Excel columns: real numbers and dates come typed; text cells go through the text rules."""
    non_null = col.dropna()
    if not non_null.empty and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in non_null):
        floats = pd.to_numeric(col, errors="coerce").astype("float64")
        nonfinite = int((~floats.dropna().apply(math.isfinite)).sum())
        floats = floats.where(floats.apply(lambda v: math.isfinite(v) if v == v else False))
        rep = ColumnReport(name, original, "DOUBLE", "number", int(col.isna().sum()), 0, nonfinite)
        fin = floats.dropna()
        if not fin.empty and (fin == fin.round()).all() and fin.abs().max() < 2 ** 53:
            rep.final_type = "BIGINT"
            return floats.round().astype("Int64"), rep
        return floats, rep
    if not non_null.empty and all(isinstance(v, (pd.Timestamp,)) or hasattr(v, "year") for v in non_null):
        values = pd.to_datetime(col, errors="coerce").astype("datetime64[us]")
        has_time = (values.dropna().dt.normalize() != values.dropna()).any()
        rep = ColumnReport(name, original, "TIMESTAMP" if has_time else "DATE", "excel_date", int(col.isna().sum()))
        return (values if has_time else _as_dates(values)), rep
    as_text = col.map(lambda v: None if v is None or (isinstance(v, float) and math.isnan(v)) else str(v))
    as_text = as_text.where(~as_text.isin(NA_STRINGS))
    return _convert_text_column(name, original, as_text)


# --- public API -------------------------------------------------------------------

def to_typed_frame(raw: bytes, filename: str) -> tuple[pd.DataFrame, LoadReport]:
    if not raw:
        raise ValueError("The file is empty.")
    df, file_type, encoding = _read_frame(raw, os.path.basename(filename or "upload.csv"))
    names = _clean_names(list(df.columns))
    originals = [str(c) for c in df.columns]
    df.columns = names
    out, reports = {}, []
    for name, original in zip(names, originals):
        convert = _convert_typed_column if file_type in ("xlsx", "xls") else _convert_text_column
        series, rep = convert(name, original, df[name])
        if name != original:
            rep.notes.append(f"renamed from {original!r}")
        out[name] = series
        reports.append(rep)
    typed = pd.DataFrame(out, index=df.index)
    return typed, LoadReport(os.path.basename(filename or ""), file_type, encoding, len(typed), reports)


def load(file_bytes: bytes, filename: str):
    """Load an upload into an in-memory DuckDB table. Returns (connection, table name, LoadReport)."""
    import duckdb

    typed, report = to_typed_frame(file_bytes, filename)
    con = duckdb.connect()
    con.register("_upload", typed)
    con.execute(f'CREATE TABLE "{TABLE}" AS SELECT * FROM _upload')
    con.unregister("_upload")
    # Read the types DuckDB actually stored, so the report matches the table.
    stored = dict(con.execute(f"SELECT column_name, data_type FROM information_schema.columns "
                              f"WHERE table_name = '{TABLE}'").fetchall())
    for col in report.columns:
        col.final_type = {"TIMESTAMP_NS": "TIMESTAMP", "TIMESTAMP_US": "TIMESTAMP"}.get(stored[col.name], stored[col.name])
    return con, TABLE, report
