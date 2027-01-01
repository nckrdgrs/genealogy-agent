"""Start the app, or reset the login from the command line."""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(prog="genealogy_agent")
    parser.add_argument("command", nargs="?", default="serve", choices=["serve", "reset-password"])
    args = parser.parse_args()
    if args.command == "reset-password":
        from .app import hash_password
        from .db import Database

        password = getpass.getpass("New password: ") if sys.stdin.isatty() else sys.stdin.readline().rstrip("\n")
        if len(password) < 8:
            sys.exit("Use at least 8 characters.")
        db = Database(Path(os.environ.get("GENEALOGY_DATA", "/data")) / "genealogy.sqlite3")
        db.set("password", hash_password(password))
        with db.tx() as conn:
            conn.execute("DELETE FROM session")
        print("Password changed. Sign in again in the browser.")
        return

    import uvicorn

    from .app import create_app

    try:
        app = create_app()
    except PermissionError as exc:
        sys.exit(f"The app cannot write to {exc.filename}. Give the container's user access to that folder; "
                 "the README explains how.")
    except RuntimeError as exc:
        sys.exit(str(exc))
    uvicorn.run(app, host=os.environ.get("GENEALOGY_BIND", "127.0.0.1"),
                port=int(os.environ.get("GENEALOGY_PORT", "8080")), timeout_graceful_shutdown=5, access_log=False,
                log_config=None)  # logs.py takes in what the server reports


if __name__ == "__main__":
    main()
