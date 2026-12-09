"""Restore de um dump custom num banco descartável. Ver docs/OPERATIONS.md.

Não usa o DATABASE_URL do app e não apaga objeto no B2.
"""
from __future__ import annotations

import sys

from app.backup.restaurar import main as _main


def main(argv: list[str] | None = None) -> int:
    return _main(sys.argv[1:] if argv is None else argv)


if __name__ == "__main__":
    sys.exit(main())
