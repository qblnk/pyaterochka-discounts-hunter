"""Тонкая обёртка для запуска прототипа без установки пакета.

    python run_prototype.py --demo
    python run_prototype.py --city Москва --category Молочная
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))

from hunter.cli import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
