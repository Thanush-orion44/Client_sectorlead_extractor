"""Settings: non-secret values from config.yaml, secrets from environment / .env."""
from __future__ import annotations

import os
from pathlib import Path

import yaml
from dotenv import load_dotenv
from pydantic import BaseModel, Field


class LLMConfig(BaseModel):
    provider: str = "gemini"
    model: str = "gemini-3.5-flash-lite"
    base_url: str = ""
    json_mode: bool = True
    requests_per_minute: int = 10
    max_retries: int = 4
    timeout_s: int = 60
    max_input_chars: int = 12000


class SearchConfig(BaseModel):
    provider: str = "serper"
    country: str = "in"
    results_per_query: int = 10
    max_queries: int = 40


class FetchConfig(BaseModel):
    user_agent: str = "SectorLeadAgents/2.10 (+mailto:your-team@example.com)"
    per_domain_delay_s: float = 1.0
    timeout_s: int = 20
    max_bytes: int = 2_000_000
    respect_robots: bool = True
    use_browser_fallback: bool = False
    max_retries: int = 2


# Always treated as directories (name + city only), whatever config.yaml lists. config.yaml can add more.
BUILTIN_DIRECTORY_DOMAINS = [
    "indiamart.com", "tradeindia.com", "exportersindia.com", "justdial.com", "sulekha.com", "yellowpages.in",
    "thomasnet.com", "infoisinfo.co.in", "kompass.com", "dial4trade.com", "ecplaza.net", "tradekey.com",
    "alibaba.com", "made-in-china.com", "globalsources.com", "asklaila.com", "clickindia.com",
]


class DirectoryConfig(BaseModel):
    mode: str = "name_only"  # name_only | skip
    per_domain_delay_s: float = 3.0
    domains: list[str] = Field(default_factory=lambda: list(BUILTIN_DIRECTORY_DOMAINS))


class DiscoveryConfig(BaseModel):
    max_sources: int = 60
    min_score: float = 0.35
    classify_batch_size: int = 12
    blocked_domains: list[str] = Field(default_factory=lambda: [
        "facebook.com", "instagram.com", "youtube.com", "linkedin.com", "twitter.com",
        "x.com", "pinterest.com", "tiktok.com", "wikipedia.org", "amazon.in",
        "amazon.com", "flipkart.com", "ebay.com", "alibaba.com",
    ])


class ExtractionConfig(BaseModel):
    max_pages_per_source: int = 5
    max_companies_per_source: int = 100
    max_pages_per_company: int = 4
    linkedin_search: bool = True
    default_region: str = "IN"
    follow_member_links: bool = True     # association/forum sites: also read the member-list pages they link to
    max_member_pages: int = 3
    strict_city: bool = True             # site never mentions the company's city -> keep URL, withhold contacts


class OutputConfig(BaseModel):
    backend: str = "csv"  # csv | sheets
    csv_dir: str = "output"
    sheet_id: str = ""
    service_account_file: str = ""
    sources_tab: str = "Sources"
    leads_tab: str = "Leads"


class Settings(BaseModel):
    db_path: str = "data/leads.db"
    llm: LLMConfig = Field(default_factory=LLMConfig)
    search: SearchConfig = Field(default_factory=SearchConfig)
    fetch: FetchConfig = Field(default_factory=FetchConfig)
    directories: DirectoryConfig = Field(default_factory=DirectoryConfig)
    discovery: DiscoveryConfig = Field(default_factory=DiscoveryConfig)
    extraction: ExtractionConfig = Field(default_factory=ExtractionConfig)
    output: OutputConfig = Field(default_factory=OutputConfig)


def _find_config(path) -> Path:
    """Explicit path > $LEADAGENTS_CONFIG > ./config.yaml > the project's own config.yaml.
    The last fallback means running from the wrong folder no longer creates a second data/ and output/."""
    if path or os.environ.get("LEADAGENTS_CONFIG"):
        return Path(path or os.environ["LEADAGENTS_CONFIG"]).resolve()
    here = Path.cwd() / "config.yaml"
    project = Path(__file__).resolve().parents[2] / "config.yaml"
    return (here if here.exists() or not project.exists() else project).resolve()


def load_settings(path: str | os.PathLike | None = None) -> Settings:
    """Load config.yaml (if present) and apply environment overrides. Relative paths in the config
    (db_path, csv_dir, service-account file) are resolved against the config file's folder, not the
    folder the command was typed in."""
    cfg_path = _find_config(path)
    base = cfg_path.parent
    load_dotenv(base / ".env")
    load_dotenv()
    data: dict = {}
    if cfg_path.exists():
        data = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    settings = Settings(**data)
    if os.environ.get("SHEET_ID"):
        settings.output.sheet_id = os.environ["SHEET_ID"]
    if os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE"):
        settings.output.service_account_file = os.environ["GOOGLE_SERVICE_ACCOUNT_FILE"]

    def anchor(p: str) -> str:
        return p if not p or Path(p).is_absolute() else str(base / p)

    settings.directories.domains = sorted(set(settings.directories.domains) | set(BUILTIN_DIRECTORY_DOMAINS))
    settings.db_path = anchor(settings.db_path)
    settings.output.csv_dir = anchor(settings.output.csv_dir)
    settings.output.service_account_file = anchor(settings.output.service_account_file)
    return settings


def require_env(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise RuntimeError(
            f"Missing {name}. Copy .env.example to .env and set it (see README, 'Keys you need')."
        )
    return value
