from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # LLM
    llm_provider: str = "anthropic"
    llm_model: str = ""
    anthropic_api_key: str = ""
    openai_api_key: str = ""

    # Embeddings (optional; empty provider = keyword matching only)
    embedding_provider: str = ""     # "openai" or "voyage"
    embedding_model: str = ""
    voyage_api_key: str = ""

    # Storage
    database_url: str = "sqlite:///./prebunk.db"

    # Monitoring
    # comma-separated connector names to disable entirely, e.g. "gtrends,gdelt"
    # valid names: rss, telegram, reddit, youtube, gtrends, x, bluesky,
    # mastodon, gdelt, wikipedia
    sources_disabled: str = ""
    monitor_keywords: str = ""
    rss_feeds: str = ""
    telegram_channels: str = ""
    telegram_ignore_keywords: bool = False   # ingest all posts from curated channels
    reddit_subreddits: str = ""
    reddit_client_id: str = ""
    reddit_client_secret: str = ""
    youtube_api_key: str = ""
    x_bearer_token: str = ""
    gtrends_geo: str = ""
    mastodon_instance: str = ""      # e.g. mastodon.social; empty = connector off
    bluesky_handle: str = ""         # e.g. yourname.bsky.social
    bluesky_app_password: str = ""   # app password, never the main password
    wikipedia_lang: str = "en"       # Wikipedia language edition for edit-surge monitoring
    factcheck_api_key: str = ""      # Google Fact Check Tools API

    # Adaptive keywords: "suggest" surfaces rising terms for one-click
    # adoption, "auto" also promotes top spiking terms automatically,
    # "off" keeps searches on MONITOR_KEYWORDS only
    adaptive_keywords: str = "suggest"

    # Forecasting mode: "on" = fully automatic, "confirm" = extracted events
    # wait for journalist confirmation before narratives are predicted,
    # "off" = no event extraction or forecasting at all
    forecasting: str = "confirm"

    # Language for all analysis output (clusters, briefs, forecasts)
    programme_language: str = ""     # e.g. "Romanian"; empty = English

    # Alerts (Telegram bot)
    telegram_bot_token: str = ""
    telegram_alert_chat_id: str = ""
    alert_threat_threshold: float = 7.0
    alert_coordination_threshold: float = 7.0

    # Data retention: raw signals older than this many days are rolled up
    # into anonymous daily counts and deleted. Learning (clusters, briefs,
    # feedback, embeddings, terms) is kept forever. 0 = never purge.
    # Below 14 degrades coordination/discovery; 30 is safe for everything.
    signal_retention_days: int = 30

    # Scheduler
    ingest_interval_minutes: int = 0


settings = Settings()


def csv(value: str) -> list[str]:
    return [v.strip() for v in value.split(",") if v.strip()]
