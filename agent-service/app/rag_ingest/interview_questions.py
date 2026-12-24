from __future__ import annotations

from .common import run_ingest
from .sources import INTERVIEW_QUESTIONS


def main() -> None:
    run_ingest(INTERVIEW_QUESTIONS)


if __name__ == "__main__":
    main()

