"""在独立临时 PostgreSQL schema 中验证，不触碰现有业务表。"""

import os
import secrets
import subprocess
import sys
from pathlib import Path

import psycopg
from psycopg import sql

ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    env = os.environ.copy()
    env["DJANGO_SECRET_KEY"] = secrets.token_hex(32)
    env["DJANGO_DEBUG"] = "1"
    database = env.get("PGDATABASE", "travel_approval")
    schema = f"a_verify_{secrets.token_hex(8)}"
    with psycopg.connect(
        dbname=database,
        user=env.get("PGUSER", "ta"),
        host=env.get("PGHOST", ""),
        password=env.get("PGPASSWORD", ""),
        port=env.get("PGPORT", ""),
        autocommit=True,
    ) as connection:
        connection.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            # search_path 不包含 public，迁移和测试只能落入本次独立 schema。
            env["PGOPTIONS"] = f"-c search_path={schema}"
            env["PGDATABASE"] = database
            env["PGTESTDATABASE"] = database
            for args in (
                ["manage.py", "check"],
                ["manage.py", "makemigrations", "--check", "--dry-run"],
                ["-m", "ruff", "check", "."],
                ["-m", "ruff", "format", "--check", "."],
                ["-m", "pytest", "--reuse-db", *sys.argv[1:]],
            ):
                result = subprocess.run([sys.executable, *args], cwd=ROOT, env=env, check=False)
                if result.returncode:
                    return result.returncode
            return 0
        finally:
            connection.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


if __name__ == "__main__":
    raise SystemExit(main())
