"""Resets the admin password from the command line, when both the password and the recovery code are lost.

Run it where the site runs, in the project folder:
    docker compose exec web python -m app.reset_password     # the site runs in Docker (e.g. on an Orange Pi)
    .venv/bin/python -m app.reset_password                   # the site runs without Docker

Asks for a new password, stores it and prints a new recovery code (the old one stops working).
Speaks the language set by ECM_LANG.
"""
import getpass
import sys

from . import models  # noqa: F401  (so that create_all knows the tables)
from .auth import new_recovery_code, password_problem, set_password
from .db import Base, SessionLocal, engine
from .i18n import _


def main() -> int:
    Base.metadata.create_all(engine)  # in case the database is brand new
    password = getpass.getpass(_("New admin password: "))
    problem = password_problem(password, getpass.getpass(_("Once more: ")))
    if problem:
        print(_("{problem}. Nothing was changed.", problem=problem), file=sys.stderr)
        return 1
    with SessionLocal() as db:
        set_password(db, password)
        code = new_recovery_code(db)
    print(_("Password changed."))
    print(_("New recovery code: {code}", code=code))
    print(_("Keep it: with it you can set a new password on the login page (“Forgot password?”)."))
    return 0


if __name__ == "__main__":
    sys.exit(main())
