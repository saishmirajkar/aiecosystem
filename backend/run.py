"""Run the imported API using the managed service port."""
import os

import uvicorn
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.modules.erp_core.seed import seed_reference_data


def main() -> None:
    settings = get_settings()
    # Original Alembic migrations remain the schema source of truth.
    # A session-level lock serializes migrations across simultaneous starts.
    engine = create_engine(settings.database_url)
    with engine.connect() as connection:
        connection.execute(text("SELECT pg_advisory_lock(727002)"))
        try:
            # If the database was previously on client/company-x merge revision 0005,
            # revision 0004 (workforce) is already applied; re-point to 0004 so yh01 upgrades cleanly.
            connection.execute(
                text(
                    "UPDATE alembic_version SET version_num = '0004' "
                    "WHERE version_num = '0005'"
                )
            )
            connection.commit()
            command.upgrade(Config("alembic.ini"), "head")
            # Upgrade existing installations without resetting users or custom roles.
            with Session(engine) as db:
                seed_reference_data(db)
                db.commit()
        finally:
            connection.execute(text("SELECT pg_advisory_unlock(727002)"))
    engine.dispose()
    uvicorn.run("app.main:app", host="0.0.0.0", port=int(os.environ["PORT"]))


if __name__ == "__main__":
    main()
