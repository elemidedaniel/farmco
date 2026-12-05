"""Owner recovery from the computer FarmCo runs on:  python -m app.cli reset-owner USERNAME

Only someone who can open this computer can run it. It gives that account a one-time code and signs it out everywhere."""
import sys

from sqlalchemy import select

from . import security
from .db import default_url, make_engine, make_sessionmaker, run_migrations
from .models import User


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] != "reset-owner":
        print("Usage: python -m app.cli reset-owner USERNAME")
        return 2
    url = default_url()
    run_migrations(url)
    with make_sessionmaker(make_engine(url))() as db:
        user = db.scalar(select(User).where(User.username == argv[1].strip().lower()))
        if user is None:
            print("No account with that username.")
            return 1
        temp = security.temporary_pin()
        user.pin_hash, user.must_change, user.active = security.hash_pin(temp), True, True
        security.clear_lock(db, user.username)
        security.revoke_sessions(db, user.id)
        security.log_event(db, "pin_reset", user.username, "this computer", detail="recovery from the command line")
        db.commit()
    print(f"\n  One-time code for {argv[1]}:  {temp}\n  Sign in with it. FarmCo will ask for a new PIN straight away.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
