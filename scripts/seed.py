from __future__ import annotations

import argparse
import secrets
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from parley.config import load_settings  # noqa: E402
from parley.db import Database  # noqa: E402
from parley.db.migrate import upgrade  # noqa: E402
from parley.services import users  # noqa: E402


def ensure_account(s, org, email, name, role, password):
    existing = users.get_by_email(s, email)
    if existing is not None:
        return email, role, None
    secret = password or secrets.token_urlsafe(9)
    users.create_user(
        s, org_id=org.id, email=email, name=name, role=role, password=secret
    )
    return email, role, secret


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Create the database, an organization and an admin account."
    )
    parser.add_argument("--org-name", default="Parley")
    parser.add_argument("--admin-email", default="admin@example.com")
    parser.add_argument("--admin-name", default="Admin")
    parser.add_argument("--admin-password", default=None)
    parser.add_argument("--demo", action="store_true")
    args = parser.parse_args()

    settings = load_settings()
    if args.demo and settings.is_production:
        sys.exit("Refusing to create demo accounts when PARLEY_ENV=production.")

    upgrade(settings.database_url)
    db = Database(settings.database_url)
    accounts = []
    with db.session() as s:
        org = users.ensure_org(s, args.org_name)
        accounts.append(
            ensure_account(
                s, org, args.admin_email, args.admin_name, "admin", args.admin_password
            )
        )
        if args.demo:
            accounts.append(
                ensure_account(
                    s, org, "evaluator@example.com", "Demo Evaluator", "evaluator", None
                )
            )
            accounts.append(
                ensure_account(
                    s, org, "candidate@example.com", "Demo Candidate", "interviewee", None
                )
            )
    db.dispose()

    print(f"Database: {settings.database_url}")
    for email, role, secret in accounts:
        if secret is None:
            print(f"{role:<12} {email:<28} already exists")
        else:
            print(f"{role:<12} {email:<28} password: {secret}")
    print("Passwords are shown once. Store them somewhere safe.")


if __name__ == "__main__":
    main()
