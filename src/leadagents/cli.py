"""Command line: discover -> (human review) -> sync-review -> extract -> export."""
from __future__ import annotations

import argparse
import logging
import os
import sys

from .config import load_settings
from .db import Database
from .output import (approve_by_score, export_leads, export_sources, export_xlsx, make_backend, sync_review)


def _common(p: argparse.ArgumentParser) -> None:
    p.add_argument("--sector", required=True, help='e.g. "steel utensils"')
    p.add_argument("--state", required=True, help='e.g. "Tamil Nadu"')


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="leadagents", description=__doc__)
    ap.add_argument("--config", default=None, help="path to config.yaml (default: ./config.yaml)")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("discover", help="Agent 1: find source websites and export them for review")
    _common(p)
    p.add_argument("--max-queries", type=int, default=None)
    p.add_argument("--dry-run", action="store_true", help="print the search queries and stop (no API calls)")

    p = sub.add_parser("sync-review", help="read the approve column (Y/N) back from the Sources sheet/CSV")
    _common(p)
    p.add_argument("--approve-all-above", type=float, default=None, metavar="SCORE",
                   help="testing shortcut: approve every pending source with score >= SCORE")

    p = sub.add_parser("extract", help="Agent 2: crawl approved sources, extract businesses, write the Leads output")
    _common(p)
    p.add_argument("--limit", type=int, default=None, help="stop after this many new businesses")
    p.add_argument("--dry-run", action="store_true", help="list approved sources and stop")

    p = sub.add_parser("export", help="(re)write outputs: push unexported leads, or --xlsx for a full Excel file")
    _common(p)
    p.add_argument("--xlsx", metavar="PATH", help="write everything for this job to an .xlsx file")

    p = sub.add_parser("status", help="show counts for a sector/state job")
    _common(p)

    p = sub.add_parser("reset-leads", help="delete this job's extracted leads (and leads.csv) and re-queue its "
                                           "crawled sources, e.g. after upgrading the tool. Sources/approvals are kept")
    _common(p)

    sub.add_parser("doctor", help="check keys, config and connectivity-free setup")
    return ap


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s", datefmt="%H:%M:%S")
    for noisy in ("httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def cmd_doctor(settings) -> int:
    ok = True

    def check(label: str, good: bool, fix: str = "") -> None:
        nonlocal ok
        print(f"  [{'ok' if good else '!!'}] {label}" + ("" if good else f"  -> {fix}"))
        ok &= good

    print("Setup check (no network calls):")
    llm = settings.llm
    key_env = {"gemini": "GEMINI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}.get(llm.provider)
    if key_env:
        check(f"LLM provider '{llm.provider}', model '{llm.model}': {key_env} set", bool(os.environ.get(key_env)),
              f"set {key_env} in .env")
    else:
        check(f"LLM provider '{llm.provider}' base_url set", bool(llm.base_url), "set llm.base_url in config.yaml")
    if settings.search.provider == "serper":
        check("SERPER_API_KEY set", bool(os.environ.get("SERPER_API_KEY")), "set SERPER_API_KEY in .env")
    else:
        check(f"search provider '{settings.search.provider}'", True)
    check("fetch.user_agent has a real contact", "example.com" not in settings.fetch.user_agent,
          "put your team's email in fetch.user_agent so site owners can reach you")
    if settings.output.backend == "sheets":
        sa = settings.output.service_account_file
        check("SHEET_ID set", bool(settings.output.sheet_id), "set SHEET_ID in .env")
        check("service-account JSON exists", bool(sa) and os.path.exists(sa), "set GOOGLE_SERVICE_ACCOUNT_FILE in .env")
    else:
        check(f"output backend '{settings.output.backend}' -> {settings.output.csv_dir}/", True)
    print("All good." if ok else "Fix the items marked !! before a live run.")
    return 0 if ok else 1


def main(argv: list[str] | None = None) -> int:
    try:
        return _run(argv)
    except (RuntimeError, ValueError) as e:      # missing key, bad config value
        print(f"error: {e}", file=sys.stderr)
        return 2


def _run(argv: list[str] | None) -> int:
    args = build_parser().parse_args(argv)
    _setup_logging(args.verbose)
    settings = load_settings(args.config)
    if args.cmd == "doctor":
        return cmd_doctor(settings)

    db = Database(settings.db_path)
    try:
        job_id = db.get_or_create_job(args.sector, args.state)

        if args.cmd == "discover":
            from .agent1_discovery import run_discovery
            from .llm import make_llm
            from .search import make_search
            if args.dry_run:
                print("(seed queries only; a real run also adds LLM-written ones)", file=sys.stderr)
                res = run_discovery(settings, db, None, None, args.sector, args.state, args.max_queries,
                                    dry_run=True)
                print("\n".join(res["queries"]))
                return 0
            res = run_discovery(settings, db, make_llm(settings.llm), make_search(settings.search),
                                args.sector, args.state, args.max_queries)
            backend = make_backend(settings.output)
            n = export_sources(db, backend, job_id)
            print(res)
            print(f"\n{n} sources written to {backend.describe()}.\n"
                  f"NEXT: open the Sources list, put Y (approve) or N (reject) in the `approve` column, save,\n"
                  f"then run: leadagents sync-review --sector \"{args.sector}\" --state \"{args.state}\"")
            return 0

        if args.cmd == "sync-review":
            backend = make_backend(settings.output)
            if args.approve_all_above is not None:
                n = approve_by_score(db, job_id, args.approve_all_above)
                export_sources(db, backend, job_id)
                print(f"Approved {n} pending sources with score >= {args.approve_all_above}.")
            else:
                print(sync_review(db, backend, job_id))
            print(db.stats(job_id))
            return 0

        if args.cmd == "extract":
            from .agent2_extraction import run_extraction
            from .fetch import Fetcher
            from .llm import make_llm
            from .search import make_search
            if args.dry_run:
                res = run_extraction(settings, db, None, None, None, args.sector, args.state, dry_run=True)
                print(f"{len(res['approved_sources'])} approved sources:")
                for sid, url in res["approved_sources"]:
                    print(f"  [{sid}] {url}")
                return 0
            if not db.list_sources(job_id, "approved"):
                st = db.stats(job_id)["sources"]
                print("No approved sources to extract from, so nothing was done.\n"
                      f"Sources for this sector/state: {st or 'none yet'}.\n"
                      + ("Run `leadagents discover ...` first." if not st else
                         "Open sources_review.csv (or the Sources tab), put Y in the `approve` column, then run "
                         "`leadagents sync-review ...` and `leadagents extract ...` again."))
                return 0
            fetcher = Fetcher(settings.fetch, settings.directories.domains, settings.directories.per_domain_delay_s)
            res = run_extraction(settings, db, make_llm(settings.llm), make_search(settings.search), fetcher,
                                 args.sector, args.state, args.limit)
            backend = make_backend(settings.output)
            n = export_leads(db, backend, job_id)
            print(res)
            print(f"\n{n} new leads written to {backend.describe()}.")
            return 0

        if args.cmd == "export":
            if args.xlsx:
                print(f"Wrote {export_xlsx(db, job_id, args.xlsx)}")
            backend = make_backend(settings.output)
            print(f"{export_leads(db, backend, job_id)} leads pushed to {backend.describe()}")
            return 0

        if args.cmd == "reset-leads":
            n, m = db.reset_leads(job_id)
            note = ""
            if settings.output.backend == "csv":
                job = db.get_job(job_id)
                old = make_backend(settings.output).remove_leads(job["sector"], job["state"])
                if old:
                    note = f" Old file kept as {old}."
            else:
                note = " The Google Sheet 'Leads' tab was NOT cleared; delete its rows by hand."
            print(f"Deleted {n} leads, re-queued {m} sources.{note}\nNow run: leadagents extract ...")
            return 0

        if args.cmd == "status":
            print(db.stats(job_id))
            for src in db.list_sources(job_id):
                if src["status"] in ("approved", "done", "failed"):
                    print(f"  [{src['id']}] {src['status']:<9} {src['domain']:<22} {src['note'] or ''}")
            return 0
    finally:
        db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
