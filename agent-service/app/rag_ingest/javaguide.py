from __future__ import annotations

from .common import run_ingest
from .sources import JAVAGUIDE


def main() -> None:
    run_ingest(JAVAGUIDE)


if __name__ == "__main__":
    main()

