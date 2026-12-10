import os
import secrets

from sqlalchemy.dialects.postgresql import insert

from backend.clients.auth import Client, password_hash
from backend.clients.db import Session


def main():
    password = os.environ["DEMO_PASSWORD"]
    salt = secrets.token_hex(16)
    with Session.begin() as db:
        db.execute(insert(Client).values(
            username=os.environ.get("DEMO_USERNAME", "demo"), role="client", password_hash=f"{salt}:{password_hash(password, salt)}",
        ).on_conflict_do_nothing(index_elements=["username"]))


if __name__ == "__main__":
    main()
