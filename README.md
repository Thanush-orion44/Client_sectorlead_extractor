# Sector Lead Agents (v2.10)

Two cooperating agents that turn a **sector + state** (e.g. *steel utensils, Tamil Nadu*) into a sheet of businesses with owner, phone, email, website and LinkedIn.

```
discover ─► Agent 1: searches for associations, directories, forums, consultancies → ranks them
               │   writes "Sources" (CSV or Google Sheet tab)
               ▼
        YOU review: put Y / N in the `approve` column
               │   sync-review reads it back
               ▼
extract  ─► Agent 2: reads approved sources → company names → each company's own site
               │   → phone / email / LinkedIn (regex) + owner name (regex, then LLM)
               ▼
        "Leads" (CSV or Google Sheet tab)
```

The agents never call each other. They share a SQLite file (`data/leads.db`) and the review sheet, so each step can be re-run, resumed after a crash or quota stop, or run on a different day.

**Not RAG.** There is no vector store. The LLM is used only for: query expansion, judging source relevance, reading company lists off a page, owner names when the regex finds none, and translating non-Latin company names. Phones, emails, LinkedIn links and normalisation are plain code.

## Quick start

```bash
python -m venv .venv && source .venv/bin/activate     # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
cp .env.example .env                                    # then fill in the keys
python -m pytest -q                                     # 60 offline tests, no keys needed
leadagents doctor                                       # checks setup, makes no network calls
```

Paths in `config.yaml` (`db_path`, `csv_dir`) are relative to the config file, so the tool writes to the same `data/` and `output/` whichever folder you run it from.

Edit `config.yaml` → `fetch.user_agent`: put your team's real contact email there.

### Keys you need

| Key | Used for | Where | Cost |
|---|---|---|---|
| `GEMINI_API_KEY` | LLM (default provider) | aistudio.google.com → *Get API key* | free tier, rate-limited |
| `SERPER_API_KEY` | Agent 1 search, company-website lookup | serper.dev → sign up | free credits on signup, then paid |
| Google service account | only if `output.backend: sheets` | see below | free |

Free-tier limits and model names change. Check them in each console and set `llm.model` in `config.yaml` to a model your free tier currently offers.

### Google Sheets output (optional)

1. console.cloud.google.com → new project → **APIs & Services → Library → Google Sheets API → Enable**.
2. **IAM & Admin → Service Accounts → Create**; open it → **Keys → Add key → JSON**.
3. Save the file as `credentials/service_account.json` (git-ignored; never commit it).
4. Create a Google Sheet and **Share** it with the `client_email` inside that JSON, as *Editor*.
5. `.env`: set `SHEET_ID` (the part of the sheet URL between `/d/` and `/edit`) and `GOOGLE_SERVICE_ACCOUNT_FILE`.
6. `config.yaml`: `output.backend: sheets`.

The tool creates the `Sources` and `Leads` tabs itself. Without this, the default `csv` backend writes `output/sources_review.csv` and `output/leads.csv`, which open in Excel or can be imported into Sheets.

## Running a sector

```bash
S='--sector "steel utensils" --state "Tamil Nadu"'

leadagents discover $S --dry-run     # prints the built-in seed queries, no API calls
leadagents discover $S               # Agent 1 → Sources list
# open the Sources list, set approve = Y or N on each row, save
leadagents sync-review $S            # applies your Y/N
leadagents extract $S --limit 20     # small first run; drop --limit for the full run
leadagents export $S --xlsx output/steel_tn.xlsx   # optional Excel copy of everything
leadagents status $S
leadagents reset-leads $S            # clears this job's leads (other sectors stay), keeps sources; then re-run extract
```

`--limit N` stops after N new businesses. If the LLM or search quota runs out, the run stops cleanly, saves progress, and prints a hint. Run `extract` again later to continue; finished sources and companies are not repeated.

## Output columns (Leads)

`company, company_original, owner_founder, owner_title, phone, other_phones, email, other_emails, website, linkedin, linkedin_source, city, state, sector, source_url, source_type, translated, translated_fields, confidence, flags, date_scraped`

- **linkedin / linkedin_source**: `site` (a link the company publishes itself), `search_result` (found via a search for owner + company, URL only), or `search_link` (a ready-made LinkedIn search URL for you to check by hand). LinkedIn is never scraped.
- **translated**: `yes` when the company name or owner name was transliterated from another script; the original is kept in `company_original`.
- **confidence** (0–1): a heuristic from how many fields were found and how (see `agent2_extraction/confidence.py`). Sort by it when reviewing.
- **flags**: `no_website`, `no_phone`, `no_email`, `no_owner`, `site_unreachable`, `site_mismatch` (a candidate website did not mention the company, so everything from it was dropped), `city_not_on_site`, `off_sector` (the LLM judged the business deals in something else; no searches spent on it, confidence capped at 0.1), `phone_other_state` (every landline found has another state's STD code, e.g. 080 Bangalore for a Chennai firm: likely call-routing or a different company; confidence capped at 0.4), `linkedin_to_verify`, `name_from_directory`, `llm_error`.

## Rules the tool follows

- **Directories (IndiaMART, TradeIndia, ExportersIndia, JustDial, …)**: they re-route phone numbers and restrict bulk scraping. In `directories.mode: name_only` (default) only the company **name and city** are taken; the directory's phones, emails and storefront links are discarded and the company's own website is looked up via search. Set `mode: skip` to ignore directories entirely. Directory pages are fetched at a slower rate (`directories.per_domain_delay_s`).
- **No guessing owners**: an owner name is kept only if it appears word-for-word in the company's own page text next to a title (Founder, Owner, Proprietor, Managing Director, …). Otherwise the cell stays blank with a `no_owner` flag. Company names the LLM returns that are not on the source page are dropped the same way.
- **Polite fetching**: honours `robots.txt`, 1 request/second per domain, honest user-agent, size cap, retries on 429/5xx.
- **Website matching is strict**: a website is accepted only if its domain contains a distinctive word of the company's name (generic words like steel, stainless, traders, exports never count), and after crawling the site's own text must mention that name. Otherwise the website, phone, email and LinkedIn from it are dropped and the row is flagged `site_mismatch`. Expect more blank websites; a blank is safer than someone else's contacts.
- **Dedupe**: by website domain; if there is no website, by normalised company name (case, punctuation, "Pvt Ltd", bracketed notes like "(Regd.)" removed).
- **Blocked sources**: social networks and marketplaces are never stored as sources (`discovery.blocked_domains`).
- **Phones**: validated with Google's `phonenumbers` and stored as E.164 (`+91…`). Numbers next to GST/CIN/PAN/fax labels are ignored; toll-free numbers rank last.

## Switching LLM provider

Only `config.yaml` changes:

```yaml
llm:                       # paid Gemini: same provider, same key, higher limits
  provider: gemini
llm:                       # Claude
  provider: anthropic      # set ANTHROPIC_API_KEY; model = a current id from Anthropic's docs
llm:                       # self-hosted (Ollama, vLLM) or OpenRouter / Groq / Mistral
  provider: openai_compat
  base_url: http://localhost:11434/v1
  model: <your model>
```

Lower `llm.requests_per_minute` if you see rate-limit stalls. Smaller local models will leave more owner cells blank; the verification rule keeps them from inventing names.

## Layout

```
src/leadagents/
  cli.py            discover | sync-review | extract | export | status | reset-leads | doctor
  config.py db.py normalize.py htmlutil.py
  llm/              gemini, anthropic, openai_compat (+ throttle, backoff, JSON validation)
  search/           serper, ddg_fallback
  fetch/            http (robots, delay, retries), browser (optional Playwright)
  agent1_discovery/ query_gen, classify, rank, pipeline
  agent2_extraction/ listing, site_finder, company_site, contacts, owner, translate,
                    confidence, indiamart_rules, pipeline
  output/           backends (CSV, Sheets), review gate, xlsx
tests/              fixture HTML + fakes; no network, no keys
```

## Known limits

- **Never run against live services in development.** The offline tests prove the logic, the review flow and the Sheets read/write path (against a fake client). The first real run is the first real test of the Gemini and Serper request formats and of real-world page layouts. Do the first run with `--max-queries 5` and `extract --limit 10`.
- PDF sources (member lists) are read as text, first 60 pages. Scanned/image-only PDFs have no text layer and are skipped (no OCR).
- JavaScript-heavy directories may return thin pages. Enable `fetch.use_browser_fallback` (needs `pip install -e ".[browser]"` and `playwright install chromium`), or add a site-specific rule.
- Owner names are often not published by small manufacturers; expect many blanks.
- Pagination follows `rel=next` or a "Next" link only. Sites with infinite scroll or form-based paging yield the first page.
- If your use includes outreach, remember an owner's personal phone/email is personal data under India's DPDP Act 2023. This version has no do-not-contact column; add one before outreach begins.
- Respect each site's terms. This tool is built for low-volume, state-wise runs, not bulk harvesting.
