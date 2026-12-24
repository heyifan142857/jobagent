from __future__ import annotations

from .common import run_ingest
from .sources import CODING_INTERVIEW_UNIVERSITY


def main() -> None:
    run_ingest(CODING_INTERVIEW_UNIVERSITY)


if __name__ == "__main__":
    main()

