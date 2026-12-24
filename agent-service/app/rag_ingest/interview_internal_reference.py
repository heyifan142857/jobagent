from __future__ import annotations

from .common import run_ingest
from .sources import INTERVIEW_INTERNAL_REFERENCE


def main() -> None:
    run_ingest(INTERVIEW_INTERNAL_REFERENCE)


if __name__ == "__main__":
    main()

