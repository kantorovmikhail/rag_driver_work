from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    analyzer_host: str = "0.0.0.0"
    analyzer_port: int = 8082
    app_version: str = "0.2.0"
    core_url: str = "http://core:8080"
    core_public_url: str = "http://127.0.0.1:18080"
    generator_public_url: str = "http://127.0.0.1:18081"
    analyzer_public_url: str = "http://127.0.0.1:18082"
    rag_public_url: str = "http://127.0.0.1:18083"
    database_host: str = "postgres"
    database_port: int = 5432
    database_name: str = "gps_track_rag"
    database_user: str = "analyzer_runtime"
    analyzer_db_password: str | None = None
    heartbeat_interval_seconds: int = 10
    max_local_jobs: int = 1
    geographic_enrichment_enabled: bool = True
    geographic_enrichment_required: bool = False
    valhalla_url: str = "http://routing:8002"
    osm_pbf_path: Path = Path("/data/map/kazakhstan.osm.pbf")
    osm_way_index_path: Path = Path("/data/osm/kazakhstan-way-tags.sqlite")
    geographic_cache_dir: Path = Path("/data/analyzer-cache")
    long_stop_threshold_minutes: int = 120

    @property
    def database_url(self) -> URL:
        return URL.create(
            "postgresql+psycopg",
            username=self.database_user,
            password=self.analyzer_db_password,
            host=self.database_host,
            port=self.database_port,
            database=self.database_name,
        )


settings = Settings()
