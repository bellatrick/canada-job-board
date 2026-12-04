"""Command-line tools.

    python -m app.cli add-user <username> "<Display Name>"
    python -m app.cli set-password <username>
    python -m app.cli list-users
    python -m app.cli fetch

To manage the live site's users, run these with DATABASE_URL set to the
production database (see README).
"""

import getpass
import sys

from sqlmodel import Session, select

from .auth import hash_password
from .db import engine, init_db
from .fetch import run_fetch
from .models import User


def _ask_password() -> str:
    while True:
        first = getpass.getpass("Password (at least 10 characters): ")
        if len(first) < 10:
            print("Too short.")
            continue
        if first == getpass.getpass("Repeat password: "):
            return first
        print("Passwords don't match.")


def main(argv: list[str]) -> int:
    init_db()
    if not argv:
        print(__doc__)
        return 1
    command, args = argv[0], argv[1:]
    with Session(engine) as session:
        if command == "add-user" and len(args) == 2:
            username = args[0].strip().lower()
            if session.exec(select(User).where(User.username == username)).first():
                print(f"User '{username}' already exists.")
                return 1
            session.add(User(username=username, display_name=args[1], password_hash=hash_password(_ask_password())))
            session.commit()
            print(f"Added {username}.")
        elif command == "set-password" and len(args) == 1:
            user = session.exec(select(User).where(User.username == args[0].strip().lower())).first()
            if not user:
                print("No such user.")
                return 1
            user.password_hash = hash_password(_ask_password())
            session.add(user)
            session.commit()
            print("Password updated.")
        elif command == "list-users":
            for user in session.exec(select(User)):
                print(f"{user.username}\t{user.display_name}")
        elif command == "fetch":
            print(run_fetch(session).summary)
        else:
            print(__doc__)
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
