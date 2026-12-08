"""``qstudio admin-contract``: operate the admin contract's database role (Phase 2.2 B1).

    qstudio admin-contract enable-login    # the role may log in, with QSTUDIO_ADMIN_CONTRACT_PASSWORD
    qstudio admin-contract disable-login   # it may not (rotation, incident)
    qstudio admin-contract status          # version, role, login, what the role can reach
    qstudio admin-contract sql             # the contract as one SQL script (the admin repo's fixture)

Runs against ``QSTUDIO_DATABASE_URL`` (PostgreSQL) as Studio's migration user. The password comes from the
environment only and is never printed; the admin app connects with it (its own ``ADMIN_CONTRACT_DATABASE_URL``).
"""

from __future__ import annotations

import qstudio_config
import sys

from . import pg


def _connect():  # noqa: ANN202 - a psycopg connection
    import psycopg

    url = qstudio_config.environ.get("QSTUDIO_DATABASE_URL")
    if not url or url.startswith("sqlite"):
        raise SystemExit("qstudio admin-contract: QSTUDIO_DATABASE_URL must be the PostgreSQL database (the contract does not exist on SQLite).")
    return psycopg.connect(url, autocommit=True)


def enable_login() -> int:
    from psycopg import sql

    password = qstudio_config.environ.get("QSTUDIO_ADMIN_CONTRACT_PASSWORD") or ""
    if len(password) < 24:
        print("qstudio admin-contract: set QSTUDIO_ADMIN_CONTRACT_PASSWORD to a random value of at least 24 characters.", file=sys.stderr)
        return 2
    with _connect() as conn:
        conn.execute(sql.SQL("ALTER ROLE {} LOGIN PASSWORD {}").format(sql.Identifier(pg.ROLE), sql.Literal(password)))
    print(f"role {pg.ROLE} may log in (password from QSTUDIO_ADMIN_CONTRACT_PASSWORD).")
    return 0


def disable_login() -> int:
    from psycopg import sql

    with _connect() as conn:
        conn.execute(sql.SQL("ALTER ROLE {} NOLOGIN").format(sql.Identifier(pg.ROLE)))
    print(f"role {pg.ROLE} may no longer log in.")
    return 0


def status() -> int:
    with _connect() as conn:
        version = conn.execute("SELECT admin_contract.contract_version()").fetchone()
        role = conn.execute("SELECT rolcanlogin, rolsuper, rolinherit FROM pg_roles WHERE rolname = %s", (pg.ROLE,)).fetchone()
        tables = conn.execute(
            "SELECT count(*) FROM information_schema.role_table_grants WHERE grantee = %s AND table_schema <> 'admin_contract'", (pg.ROLE,)
        ).fetchone()
    print(f"contract version: {version[0] if version else 'missing'}")
    print(f"role {pg.ROLE}: " + ("missing" if role is None else f"login={'yes' if role[0] else 'no'}, superuser={'yes' if role[1] else 'no'}"))
    print(f"grants outside admin_contract: {tables[0] if tables else '?'} (must be 0)")
    return 0 if version and role and not role[1] and tables and tables[0] == 0 else 1


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    cmd = args[0] if args else ""
    if cmd == "enable-login":
        return enable_login()
    if cmd == "disable-login":
        return disable_login()
    if cmd == "status":
        return status()
    if cmd == "sql":
        sys.stdout.write(pg.sql_text())
        return 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
