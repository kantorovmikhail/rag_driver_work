from sqlalchemy import create_engine, text
from .settings import settings


engine = create_engine(settings.database_url, pool_pre_ping=True, pool_size=3, max_overflow=5)


def database_ready() -> bool:
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        return True
    except Exception:
        return False
