from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://gps_track_rag:gps_track_rag@localhost:5432/gps_track_rag"
    app_version: str = "1.0.0"
    heartbeat_interval_seconds: int = 10
    lock_lease_seconds: int = 60
    stale_job_scan_seconds: int = 15
    core_host: str = "0.0.0.0"
    core_port: int = 8080
    core_public_url: str = "http://127.0.0.1:18080"
    generator_public_url: str = "http://127.0.0.1:18081"
    analyzer_public_url: str = "http://127.0.0.1:18082"
    rag_public_url: str = "http://127.0.0.1:18083"
    analyzer_db_password: str | None = None
    rag_db_password: str | None = None


settings = Settings()
