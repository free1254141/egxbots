"""CLI runner for Layer 3 User Satisfaction, Churn & Chat Friction Behavioral Report."""

import argparse
import json
import os
import sys

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(_REPO_ROOT, "web", ".env.local"))
    load_dotenv(os.path.join(_REPO_ROOT, ".env"))
except ImportError:
    pass

from api.user_satisfaction import generate_user_satisfaction_report


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Layer 3 user satisfaction & behavioral report")
    parser.add_argument("--days", type=int, default=7, help="Lookback window in days (default: 7)")
    args = parser.parse_args()

    report = generate_user_satisfaction_report(days=args.days)
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
