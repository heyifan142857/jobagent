from __future__ import annotations

from .common import run_ingest
from .sources import CS_NOTES


def main() -> None:
    run_ingest(CS_NOTES)


if __name__ == "__main__":
    main()

