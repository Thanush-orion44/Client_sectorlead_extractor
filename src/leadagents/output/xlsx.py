"""Excel export of everything in the DB for a job (Leads + Sources sheets)."""
from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

from ..db import Database
from .rows import LEAD_COLS, SOURCE_COLS, lead_row, safe_cell, source_row


def _sheet(ws, header: list[str], rows: list[list], link_cols: tuple[str, ...]) -> None:
    ws.append(header)
    for c in ws[1]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = PatternFill("solid", fgColor="305496")
    for r in rows:
        ws.append(["" if v is None else safe_cell(v) for v in r])
    ws.freeze_panes = "A2"
    for i, name in enumerate(header, start=1):
        width = max([len(name)] + [len(str(r[i - 1])) for r in rows[:200]]) + 2
        ws.column_dimensions[get_column_letter(i)].width = min(width, 50)
        if name in link_cols:
            for row in range(2, ws.max_row + 1):
                cell = ws.cell(row=row, column=i)
                if str(cell.value).startswith("http"):
                    cell.hyperlink = str(cell.value)
                    cell.font = Font(color="0563C1", underline="single")


def export_xlsx(db: Database, job_id: int, out_path: str | Path) -> Path:
    job = db.get_job(job_id)
    wb = Workbook()
    ws = wb.active
    ws.title = "Leads"
    _sheet(ws, LEAD_COLS, [lead_row(b) for b in db.list_businesses(job_id)],
           ("website", "linkedin", "source_url"))
    ws2 = wb.create_sheet("Sources")
    _sheet(ws2, SOURCE_COLS, [source_row(s, job["sector"], job["state"], "") for s in db.list_sources(job_id)],
           ("url",))
    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return out
