from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    rag_host: str = "0.0.0.0"
    rag_port: int = 8083
    app_version: str = "0.1.0"
    core_url: str = "http://core:8080"
    core_public_url: str = "http://127.0.0.1:18080"
    generator_public_url: str = "http://127.0.0.1:18081"
    analyzer_url: str = "http://analyzer:8082"
    analyzer_public_url: str = "http://127.0.0.1:18082"
    rag_public_url: str = "http://127.0.0.1:18083"
    database_host: str = "postgres"
    database_port: int = 5432
    database_name: str = "gps_track_rag"
    database_user: str = "rag_runtime"
    database_password: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    openai_base_url: str = "https://api.openai.com/v1"
    openai_embedding_model: str = "text-embedding-3-small"
    openai_embedding_dimensions: int = 1536
    llm_provider: str = "openai"
    openai_llm_model: str = "gpt-4o-mini"
    llm_max_output_tokens: int = 512
    llm_temperature: float | None = 0.1
    llm_request_timeout_seconds: int = 45
    llm_retry_count: int = 1
    embedding_batch_size: int = 64
    embedding_max_batch_tokens: int = 24000
    embedding_max_document_tokens: int = 8191
    embedding_request_timeout_seconds: int = 30
    embedding_retry_count: int = 2
    embedding_max_documents: int = 10000
    heartbeat_interval_seconds: int = 10
    max_local_jobs: int = 1

    @property
    def database_url(self) -> URL:
        password = (
            self.database_password.get_secret_value()
            if self.database_password is not None
            else ""
        )
        return URL.create(
            "postgresql+psycopg",
            username=self.database_user,
            password=password,
            host=self.database_host,
            port=self.database_port,
            database=self.database_name,
        )

    @property
    def credentials_configured(self) -> bool:
        return bool(
            self.openai_api_key
            and self.openai_api_key.get_secret_value().strip()
        )


settings = Settings()
