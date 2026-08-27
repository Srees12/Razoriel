import pytest
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.db.session import SessionLocal, engine


def _database_available() -> bool:
    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError:
        return False
    return True


@pytest.fixture(scope="session")
def db_session():
    if not _database_available():
        pytest.skip("PostgreSQL is not reachable; skipping database-backed tests.")
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()
