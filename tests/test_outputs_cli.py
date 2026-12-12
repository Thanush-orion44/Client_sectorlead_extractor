import gspread
from openpyxl import load_workbook

from leadagents import cli
from leadagents.output import SheetsBackend, export_leads, export_sources, export_xlsx
from leadagents.output.rows import LEAD_COLS, SOURCE_COLS


class FakeWS:
    def __init__(self):
        self.values: list[list] = []
        self.frozen = 0

    def clear(self):
        self.values = []

    def update(self, values, range_name="A1", value_input_option=None):
        self.values = [list(r) for r in values]

    def freeze(self, rows=0):
        self.frozen = rows

    def get_all_values(self):
        return self.values

    def get_all_records(self):
        if not self.values:
            return []
        head, *rows = self.values
        return [dict(zip(head, r, strict=False)) for r in rows]

    def append_rows(self, rows, value_input_option=None):
        self.values.extend([list(r) for r in rows])


class FakeSheet:
    def __init__(self):
        self.tabs: dict[str, FakeWS] = {}

    def worksheet(self, title):
        if title not in self.tabs:
            raise gspread.WorksheetNotFound(title)
        return self.tabs[title]

    def add_worksheet(self, title, rows, cols):
        self.tabs[title] = FakeWS()
        return self.tabs[title]


class FakeClient:
    def __init__(self):
        self.sheet = FakeSheet()

    def open_by_key(self, key):
        return self.sheet


def _seed(db):
    job = db.get_or_create_job("steel utensils", "Tamil Nadu")
    db.upsert_source(job, "https://tnsua.org/m", "tnsua.org", "Members", "", "association", 0.9, "list")
    db.insert_business({"job_id": job, "dedupe_key": "a.in", "name": "A Steels", "name_norm": "a steels",
                        "phone": "+919845012345", "domain": "a.in", "website": "https://a.in",
                        "confidence": 0.8, "source_url": "https://tnsua.org/m"})
    return job


def test_sheets_backend_review_roundtrip_and_leads(db):
    job = _seed(db)
    client = FakeClient()
    b = SheetsBackend("sheet123", "unused.json", client=client)

    export_sources(db, b, job)
    ws = client.sheet.tabs["Sources"]
    assert ws.values[0] == SOURCE_COLS and ws.frozen == 1

    ws.values[1][0] = "Y"                                   # user ticks approve in the Sheet
    assert b.read_approvals() == {1: "approve"}

    export_sources(db, b, job)                              # re-export keeps the tick
    assert client.sheet.tabs["Sources"].values[1][0] == "Y"

    assert export_leads(db, b, job) == 1 and export_leads(db, b, job) == 0
    leads = client.sheet.tabs["Leads"].values
    assert leads[0] == LEAD_COLS and leads[1][0] == "A Steels"


def test_xlsx_export(db, tmp_path):
    job = _seed(db)
    out = export_xlsx(db, job, tmp_path / "x.xlsx")
    wb = load_workbook(out)
    assert wb.sheetnames == ["Leads", "Sources"]
    assert [c.value for c in wb["Leads"][1]] == LEAD_COLS
    assert wb["Leads"]["A2"].value == "A Steels"


def test_cli_doctor_and_dry_runs(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    for k in ("GEMINI_API_KEY", "SERPER_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    (tmp_path / "config.yaml").write_text(f"db_path: {tmp_path}/t.db\noutput:\n  csv_dir: {tmp_path}/o\n")

    assert cli.main(["doctor"]) == 1
    assert "GEMINI_API_KEY" in capsys.readouterr().out

    assert cli.main(["discover", "--sector", "steel utensils", "--state", "Tamil Nadu", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "steel utensils manufacturers Tamil Nadu" in out and "site:indiamart.com" in out

    assert cli.main(["extract", "--sector", "steel utensils", "--state", "Tamil Nadu", "--dry-run"]) == 0
    assert "0 approved sources" in capsys.readouterr().out

    assert cli.main(["status", "--sector", "steel utensils", "--state", "Tamil Nadu"]) == 0


def test_reset_leads_clears_businesses_and_requeues_sources(db, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "config.yaml").write_text(f"db_path: {tmp_path}/t.db\noutput:\n  csv_dir: {tmp_path}/o\n")
    (tmp_path / "o").mkdir()
    (tmp_path / "o" / "leads.csv").write_text("x")
    from leadagents.db import Database
    d = Database(f"{tmp_path}/t.db")
    job = _seed(d)
    d.set_source_status(1, "done")
    d.close()
    assert cli.main(["reset-leads", "--sector", "steel utensils", "--state", "Tamil Nadu"]) == 0
    assert "Deleted 1 leads, re-queued 1 sources" in capsys.readouterr().out
    d = Database(f"{tmp_path}/t.db")
    assert d.list_businesses(job) == [] and d.get_source(1)["status"] == "approved"
    assert len(list((tmp_path / "o").glob("leads_old_*.csv"))) == 1 and not (tmp_path / "o" / "leads.csv").exists()
    (tmp_path / "o" / "leads.csv").write_text("y")          # a second reset must not collide with the first archive
    d = Database(f"{tmp_path}/t.db")
    d.close()
    assert cli.main(["reset-leads", "--sector", "steel utensils", "--state", "Tamil Nadu"]) == 0
    assert len(list((tmp_path / "o").glob("leads_old_*.csv"))) >= 1


def test_extract_with_no_approved_sources_says_so(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    for k in ("GEMINI_API_KEY", "SERPER_API_KEY"):
        monkeypatch.delenv(k, raising=False)
    (tmp_path / "config.yaml").write_text(f"db_path: {tmp_path}/t.db\n")
    assert cli.main(["extract", "--sector", "steel utensils", "--state", "Tamil Nadu"]) == 0   # no keys needed
    out = capsys.readouterr().out
    assert "No approved sources" in out and "discover" in out


def test_phone_display_is_excel_safe_and_db_stays_e164(db, tmp_path):
    from leadagents.output.rows import display_phone

    assert display_phone("+919845012345") == "+91 98450 12345"
    assert display_phone("+914423456789; +919894429610") == "+91 44 2345 6789; +91 98944 29610"
    assert display_phone("") == "" and display_phone("garbage") == "garbage"
    assert " " in display_phone("+919845012345")          # contains a space, so Excel keeps it as text
    job = _seed(db)
    assert db.list_businesses(job)[0]["phone"] == "+919845012345"     # stored plain
    out = export_xlsx(db, job, tmp_path / "x.xlsx")
    assert load_workbook(out)["Leads"]["E2"].value == "+91 98450 12345"


def test_paths_anchor_to_config_folder_not_cwd(tmp_path, monkeypatch):
    from leadagents.config import load_settings

    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "config.yaml").write_text("db_path: data/x.db\noutput:\n  csv_dir: output\n")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)
    s = load_settings(proj / "config.yaml")
    assert s.db_path == str(proj.resolve() / "data" / "x.db") and s.output.csv_dir == str(proj.resolve() / "output")
