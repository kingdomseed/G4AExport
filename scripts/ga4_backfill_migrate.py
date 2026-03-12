#!/usr/bin/env python3
"""
GA4 → PostHog backfill helper

This is a thin wrapper around scripts/ga4_posthog_migrate.py tailored for
BigQuery Data Transfer backfills. It presets sensible defaults so you can
easily target a separate backfill dataset and include all events by default.

Defaults applied if not explicitly provided:
 - BQ_DATASET := $BQ_DATASET_BACKFILL or "analytics_transfer_property_id"
 - EXCLUDE_EVENT_NAMES := "" (include all events)

Usage examples:
 - Test one day (no send):
   python scripts/ga4_backfill_migrate.py --mode test --start 20250628 --end 20250628 --limit 50

 - Dry-run conversion preview:
   python scripts/ga4_backfill_migrate.py --mode dry-run --start 20250628 --end 20250628 --limit 20

 - Migrate one day to PostHog (all events):
   python scripts/ga4_backfill_migrate.py --mode migrate --start 20250628 --end 20250628

 - Migrate a backfilled range (day-by-day):
   python scripts/ga4_backfill_migrate.py --mode migrate-range --from 20250628 --to 20241101
"""

import os
import runpy
from pathlib import Path


def main():
    # Prefer an explicit backfill dataset if provided via env, otherwise default
    backfill_ds = os.getenv("BQ_DATASET_BACKFILL", "analytics_transfer_property_id")
    # Only set defaults if caller hasn't already set them or passed flags
    os.environ.setdefault("BQ_DATASET", backfill_ds)
    # Include all events by default for backfill
    os.environ.setdefault("EXCLUDE_EVENT_NAMES", "")

    script_path = Path(__file__).parent / "ga4_posthog_migrate.py"
    print(f"[Backfill preset] Using dataset={os.getenv('BQ_DATASET')} (set BQ_DATASET_BACKFILL to override)")
    print(f"[Backfill preset] Including all events (EXCLUDE_EVENT_NAMES='{os.getenv('EXCLUDE_EVENT_NAMES')}')")
    runpy.run_path(str(script_path), run_name="__main__")


if __name__ == "__main__":
    main()
