"""CSV/JSON rendering for the downloadable equipment lists.

The rows themselves always come from the API (app.web.bff), so this
module only turns already authorized data into a file. Access checks stay
in the API, exactly like on the HTML pages.
"""
from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime

from fastapi.responses import Response

# Excel interprets cells starting with these characters as formulas.
_FORMULA_PREFIXES = ("=", "+", "-", "@")


def _csv_cell(value) -> str:
    """One safe CSV cell: no formula injection, no None leaking as 'None'."""
    text = "" if value is None else str(value)
    if text[:1] in _FORMULA_PREFIXES:
        return "'" + text
    return text


def csv_response(headers, rows, filename: str) -> Response:
    """UTF-8 CSV with BOM and semicolons: double-click friendly in Excel."""
    buffer = io.StringIO()
    writer = csv.writer(
        buffer, delimiter=";", lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    writer.writerow(list(headers))
    for row in rows:
        writer.writerow([_csv_cell(value) for value in row])
    content = ("\ufeff" + buffer.getvalue()).encode("utf-8")
    return Response(
        content=content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


def json_response(payload, filename: str) -> Response:
    content = json.dumps(payload, ensure_ascii=False, indent=2)
    return Response(
        content=content.encode("utf-8"),
        media_type="application/json; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


def export_filename(prefix: str, fmt: str) -> str:
    compact = date.today().strftime("%Y%m%d")
    extension = "json" if fmt == "json" else "csv"
    return f"myequip-{prefix}-{compact}.{extension}"


def export_date(value) -> str:
    """ISO date from the API -> dd.mm.yyyy for the spreadsheet."""
    if not value:
        return ""
    try:
        return date.fromisoformat(str(value)[:10]).strftime("%d.%m.%Y")
    except ValueError:
        return str(value)


def now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()
