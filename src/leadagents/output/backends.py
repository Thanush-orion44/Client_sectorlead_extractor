"""Review-gate + lead output backends: local CSV (no setup) and Google Sheets."""
from __future__ import annotations

import csv
import time
from pathlib import Path
from typing import Protocol

from .rows import LEAD_COLS, SOURCE_COLS, parse_decision, safe_cell


class Backend(Protocol):
    def write_sources(self, rows: list[list]) -> None: ...
    def read_approvals(self) -> dict[int, str]: ...
    def append_leads(self, rows: list[list]) -> None: ...
    def describe(self) -> str: ...


def _merge_approvals(existing: dict[int, str], rows: list[list]) -> list[list]:
    """Re-exporting sources must never wipe the user's Y/N marks: keep them by source id."""
    id_idx, ap_idx = SOURCE_COLS.index("id"), SOURCE_COLS.index("approve")
    merged = []
    for r in rows:
        r = list(r)
        if not str(r[ap_idx]).strip() and int(r[id_idx]) in existing:
            r[ap_idx] = existing[int(r[id_idx])]
        merged.append(r)
    return merged


class CsvBackend:
    """Writes sources_review.csv (open in Excel/Sheets, fill the `approve` column with Y/N) and leads.csv."""

    def __init__(self, directory: str | Path):
        self.dir = Path(directory)
        self.dir.mkdir(parents=True, exist_ok=True)
        self.sources_path = self.dir / "sources_review.csv"
        self.leads_path = self.dir / "leads.csv"

    def _read_raw_approvals(self) -> dict[int, str]:
        if not self.sources_path.exists():
            return {}
        out: dict[int, str] = {}
        with self.sources_path.open(newline="", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                try:
                    sid = int(row.get("id", ""))
                except ValueError:
                    continue
                if (row.get("approve") or "").strip():
                    out[sid] = row["approve"].strip()
        return out

    def write_sources(self, rows: list[list]) -> None:
        rows = _merge_approvals(self._read_raw_approvals(), rows)
        with self.sources_path.open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(SOURCE_COLS)
            w.writerows([safe_cell(c) for c in r] for r in rows)

    def read_approvals(self) -> dict[int, str]:
        return {sid: d for sid, v in self._read_raw_approvals().items() if (d := parse_decision(v))}

    def append_leads(self, rows: list[list]) -> None:
        new = not self.leads_path.exists()
        with self.leads_path.open("a", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            if new:
                w.writerow(LEAD_COLS)
            w.writerows([safe_cell(c) for c in r] for r in rows)

    def remove_leads(self, sector: str, state: str) -> Path | None:
        """Archive leads.csv, then rewrite it without this job's rows. Other sectors' leads stay."""
        if not self.leads_path.exists():
            return None
        with self.leads_path.open(newline="", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            header = reader.fieldnames or LEAD_COLS
            job = (sector.lower(), state.lower())
            keep = [r for r in reader if ((r.get("sector") or "").lstrip("'").lower(),
                                          (r.get("state") or "").lstrip("'").lower()) != job]
        old = self.leads_path.with_name(f"leads_old_{time.strftime('%Y%m%d_%H%M%S')}.csv")
        self.leads_path.replace(old)        # never fails because an older archive already exists (Windows)
        if keep:
            with self.leads_path.open("w", newline="", encoding="utf-8-sig") as f:
                w = csv.DictWriter(f, fieldnames=header, extrasaction="ignore")
                w.writeheader()
                w.writerows(keep)
        return old

    def describe(self) -> str:
        return f"CSV files in {self.dir}/ (sources_review.csv, leads.csv)"


class SheetsBackend:
    """Google Sheets via a service account. Share the spreadsheet with the service account's email (Editor)."""

    def __init__(self, sheet_id: str, service_account_file: str, sources_tab: str = "Sources",
                 leads_tab: str = "Leads", client=None):
        import gspread

        if client is None:
            if not sheet_id or not service_account_file:
                raise RuntimeError("Sheets backend needs SHEET_ID and GOOGLE_SERVICE_ACCOUNT_FILE (see README)")
            client = gspread.service_account(filename=service_account_file)
        self.sh = client.open_by_key(sheet_id)
        self.sources_tab, self.leads_tab = sources_tab, leads_tab
        self._sheet_id = sheet_id

    def _ws(self, title: str, header: list[str]):
        import gspread

        try:
            ws = self.sh.worksheet(title)
        except gspread.WorksheetNotFound:
            ws = self.sh.add_worksheet(title=title, rows=1000, cols=max(len(header), 10))
        return ws

    def write_sources(self, rows: list[list]) -> None:
        ws = self._ws(self.sources_tab, SOURCE_COLS)
        rows = _merge_approvals(self._read_raw(ws), rows)
        ws.clear()
        ws.update(values=[SOURCE_COLS] + [[str(c) if c is not None else "" for c in r] for r in rows],
                  range_name="A1", value_input_option="RAW")
        ws.freeze(rows=1)

    @staticmethod
    def _read_raw(ws) -> dict[int, str]:
        out: dict[int, str] = {}
        try:
            records = ws.get_all_records()
        except Exception:  # empty sheet / header problems -> treat as "no approvals yet"
            return out
        for rec in records:
            try:
                sid = int(rec.get("id", ""))
            except (ValueError, TypeError):
                continue
            val = str(rec.get("approve", "")).strip()
            if val:
                out[sid] = val
        return out

    def read_approvals(self) -> dict[int, str]:
        ws = self._ws(self.sources_tab, SOURCE_COLS)
        return {sid: d for sid, v in self._read_raw(ws).items() if (d := parse_decision(v))}

    def append_leads(self, rows: list[list]) -> None:
        ws = self._ws(self.leads_tab, LEAD_COLS)
        if not ws.get_all_values():
            ws.update(values=[LEAD_COLS], range_name="A1", value_input_option="RAW")
            ws.freeze(rows=1)
        if rows:
            ws.append_rows([[("" if c is None else c) for c in r] for r in rows], value_input_option="RAW")

    def describe(self) -> str:
        return f"Google Sheet {self._sheet_id} (tabs '{self.sources_tab}' and '{self.leads_tab}')"


def make_backend(output_cfg) -> Backend:
    if output_cfg.backend == "csv":
        return CsvBackend(output_cfg.csv_dir)
    if output_cfg.backend == "sheets":
        return SheetsBackend(output_cfg.sheet_id, output_cfg.service_account_file,
                             output_cfg.sources_tab, output_cfg.leads_tab)
    raise ValueError(f"Unknown output.backend '{output_cfg.backend}' (use csv | sheets)")
