"""Give the restricted role aidflow_app (migration 0006) its login password (P1-07).

Run as the database OWNER (scripts/dev.sh migrate does this): DATABASE_URL is the owner,
APP_DATABASE_URL holds the role's name and password. Nothing secret is printed.
CREATEDB is needed for the Backups page's test restore into a scratch database (decision B8).
"""
import os
import sys

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.core.config import settings

ROLE = "aidflow_app"


def main() -> int:
    app_url = os.environ.get("APP_DATABASE_URL", "")
    if not app_url:
        print("APP_DATABASE_URL is not set: the app keeps using the owner role.")
        return 0
    url = make_url(app_url)
    if url.username != ROLE or not url.password or len(url.password) < 16:
        print(f"APP_DATABASE_URL must use user {ROLE} with a password of 16+ characters.", file=sys.stderr)
        return 1
    with create_engine(settings.database_url).begin() as connection:
        # ALTER ROLE takes no bind parameters, so PostgreSQL quotes the literal itself.
        statement = connection.execute(
            text(f"SELECT format('ALTER ROLE {ROLE} LOGIN CREATEDB PASSWORD %L', CAST(:p AS text))"),
            {"p": url.password},
        ).scalar_one()
        connection.exec_driver_sql(statement.replace("%", "%%"))
    print(f"Role {ROLE} can now log in.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
