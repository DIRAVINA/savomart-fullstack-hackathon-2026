from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """All runtime configuration comes from environment variables (or backend/.env)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg2://postgres:postgres@localhost:5432/sitescout"

    # LLM: any OpenAI-compatible chat-completions endpoint (OpenAI, Groq, Gemini's
    # OpenAI endpoint, OpenRouter, Ollama, LM Studio...). Leave LLM_BASE_URL empty to
    # run without an LLM: summaries then come from the deterministic template.
    llm_base_url: str = ""
    llm_api_key: str = ""
    llm_model: str = ""
    llm_timeout_s: int = 40

    # Savomart internal stores API
    savomart_stores_url: str = (
        "https://internal-service.savomart.in/bridge/api/store/list?is_operational=True"
    )
    savomart_stores_token: str = ""
    stores_ttl_hours: int = 6

    # Public data endpoints
    overpass_urls: str = (
        "https://overpass-api.de/api/interpreter,"
        "https://overpass.kumi.systems/api/interpreter,"
        "https://maps.mail.ru/osm/tools/overpass/api/interpreter"
    )
    nominatim_url: str = "https://nominatim.openstreetmap.org"
    http_user_agent: str = "SavoSiteScout/1.0 (Savomart hackathon demo; contact via repo)"
    osm_cache_days: int = 30

    # Catchment reuse policy
    catchment_fresh_days: int = 180
    catchment_reuse_coverage: float = 0.8

    # OFFLINE_DEMO=true generates clearly-labelled synthetic OSM data instead of calling
    # Overpass/Nominatim. Used only for tests and air-gapped development.
    offline_demo: bool = False

    seed_demo: bool = True
    frontend_dist: str = "../frontend/dist"
    cors_origins: str = "*"


@lru_cache
def get_settings() -> Settings:
    return Settings()
