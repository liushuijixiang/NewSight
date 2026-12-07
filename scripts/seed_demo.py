"""Seed the offline demo dataset.

Usage:
    python scripts/seed_demo.py     # into the configured database
    python scripts/seed_demo.py --dry-run  # show what would be written
    python scripts/seed_demo.py --clear    # remove fixture rows only

Every row is stored with data_source='fixture'. The dashboard renders the
「测试样本」badge for those rows, so demo data can never be mistaken for live data.
The API never calls this module.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from backend.app.config import settings  # noqa: E402
from backend.app.db import Database  # noqa: E402
from backend.app.fixtures_demo import clear, install_fixtures, load_demo_data  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description='Seed NewSight demo data')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--clear', action='store_true')
    parser.add_argument('--no-reads', action='store_true')
    args = parser.parse_args()
    
    blob = load_demo_data()
    print('demo dataset:')
    for q in blob['questions']:
        print('  %-18s %-12s answers=%d' % (q['topic_id'], q.get('state', '?'), len(q['answers'])))
    print('  external events: %d' % len(blob['external_events']))
    
    if args.dry_run:
        print('dry run, nothing written')
        return 0
    
    db = Database(settings.db_path)
    try:
        if args.clear:
            clear(db)
            print('fixture rows removed from', settings.db_path)
            return 0
        summary = install_fixtures(db, settings, with_read_history=not args.no_reads)
        print('written to', settings.db_path)
        for key, value in summary.items():
            print('  %-16s %s' % (key, value))
        print()
        print('These rows are tagged data_source=fixture and render as 测试样本.')
        print('To remove them: python scripts/seed_demo.py --clear')
    finally:
        db.close()
    return 0


if __name__ == '__main__':
    sys.exit(main())
