"""Demo data for development and benchmarks (refused with QSTUDIO_ENV=production).

    uv run python scripts/seed_dev.py --artifacts 5000 --listings 2000
    uv run python scripts/seed_dev.py --remove

The same as `qstudio seed-dev` and `python -m qstudio_api.seed_dev`.
"""

import sys

from qstudio_api.seed_dev import main

if __name__ == "__main__":
    sys.exit(main())
