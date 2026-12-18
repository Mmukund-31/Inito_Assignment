"""Run crashcat straight from a checkout, without installing anything:

    python run.py load data/reports-week1.txt data/reports-week2.txt
    python run.py                      # interactive shell
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))

from crashcat.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
