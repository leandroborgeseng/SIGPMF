"""Backup pg_dump antes da migração. Sai 0 desligado ou depois do upload; sai 1 se o backup ligado falhar.

O Dockerfile encadeia este comando com `&&` antes de `alembic upgrade head`.
"""
from __future__ import annotations

import sys

from app.backup.pre_migracao import main as _main


def main(argv: list[str] | None = None) -> int:
    return _main(sys.argv[1:] if argv is None else argv)


if __name__ == "__main__":
    sys.exit(main())
