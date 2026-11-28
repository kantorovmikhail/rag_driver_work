from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    generator_host: str = "0.0.0.0"
    generator_port: int = 8081
    app_version: str = "1.2.0"
    core_url: str = "http://core:8080"
    core_browser_url: str = "http://127.0.0.1:18080"
    generator_public_url: str = "http://127.0.0.1:18081"
    analyzer_public_url: str = "http://127.0.0.1:18082"
    rag_public_url: str = "http://127.0.0.1:18083"
    routing_endpoint: str = "http://routing:8002"
    database_url: str = "postgresql+psycopg://generator_runtime:generator-runtime@postgres:5432/gps_track_rag"
    route_cache_dir: str = "/data/route-cache"
    staging_dir: str = "/data/staging"
    heartbeat_interval_seconds: int = 10
    max_local_jobs: int = 1
    generator_db_password: str = "generator-runtime"


settings = Settings()
