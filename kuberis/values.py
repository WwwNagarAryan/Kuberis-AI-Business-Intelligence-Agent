"""Turn query cells into plain JSON values."""
from __future__ import annotations

import datetime as _dt
import decimal
import math
from typing import Any

import pandas as pd


def json_safe(value: Any) -> Any:
    """Turn a query cell into a plain JSON value."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int,)):
        return int(value)
    if isinstance(value, decimal.Decimal):
        return float(value)
    if isinstance(value, float):
        return None if math.isnan(value) or math.isinf(value) else value
    if isinstance(value, (_dt.datetime, pd.Timestamp)):
        return value.isoformat(sep=" ") if (value.hour or value.minute or value.second) else value.date().isoformat()
    if isinstance(value, _dt.date):
        return value.isoformat()
    if hasattr(value, "item"):  # numpy scalar
        return json_safe(value.item())
    return str(value)
