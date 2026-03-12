PostHog GA4 Migration Helper

This workspace contains a small, self-contained utility to:

- Test querying GA4 export data in BigQuery (Step 2)
- Convert GA4 events to PostHog schema and send them to PostHog (Step 3)

It follows PostHog's migration guide and is tailored to your dataset:
`your-gcp-project-id.analytics_your_property_id`.

Prerequisites

- Python 3.9+
- Google Cloud SDK (`gcloud`) with access to the BigQuery project
- A PostHog Cloud project (US or EU) and a paid product analytics plan enabled
- Your PostHog Project API Key and host (e.g., `https://us.posthog.com`)

Setup

1) Install and authenticate Google Cloud SDK:

   - Local, repo-pinned SDK (recommended here):
     - Extract `google-cloud-cli-darwin-arm.tar` in this folder (we provide steps below), or use Homebrew.
   - Login and set application default creds (after install):
     - `./google-cloud-sdk/bin/gcloud auth login`
     - `./google-cloud-sdk/bin/gcloud auth application-default login`

2) Create and activate a virtual environment, then install deps:

   - `python3 -m venv .venv && source .venv/bin/activate`
   - `pip install -r requirements.txt`

3) Configure environment:

   - Copy `.env.example` to `.env` and fill values:
     - `cp .env.example .env`
   - Required values:
     - `GCP_PROJECT_ID`: `your-gcp-project-id`
     - `BQ_DATASET`: `analytics_your_property_id`
     - `PH_PROJECT_API_KEY`: from your PostHog project settings
     - `PH_HOST`: `https://us.posthog.com` or `https://eu.posthog.com`
     - `PH_PROJECT_ID`: `your-posthog-project-id`
     - `PH_PERSONAL_API_KEY`: Personal API token to query with HogQL (optional)
     - `START_DATE` / `END_DATE` in `YYYYMMDD` (date-sharded table suffixes)

4) Step 2 – Test querying GA4 in BigQuery:

   - `python scripts/ga4_posthog_migrate.py --mode test --limit 20`
   - Include intraday tables (optional): add `--include-intraday`
   - Include all events (no excludes): pass `--exclude ""`

   Extra utilities:
   - List top events in GA4 range: `--mode events-summary`
   - ID coverage check: `--mode ids`

   This prints sample events, confirms access, and shows distinct event names.

5) Step 3 – Convert and dry-run (no network to PostHog):

   - `python scripts/ga4_posthog_migrate.py --mode dry-run --limit 50`
   - Include all events: `--exclude ""`

   This converts to PostHog schema and prints a few converted payloads.

6) Step 3 – Send a small batch to PostHog:

   - `python scripts/ga4_posthog_migrate.py --mode migrate --limit 200`
   - Include all events: `--exclude ""`

7) Verify in PostHog (optional; requires PAT):

   - `python scripts/ga4_posthog_migrate.py --mode ph-scan --start 20250810 --end 20250810`
   - Note: ph-scan is optional and only used for sanity checks. It requires a Personal API Key (PAT). If the PAT is not set, the script exits clearly with: “No valid PostHog Personal API Key provided. ph-scan is optional and only used for sanity checks.”
   - Verify yesterday’s ingestion (optional shortcut):
     - `python scripts/ga4_posthog_migrate.py --mode verify-yesterday`
     - Requires PAT; otherwise exits clearly.

8) Migrate a whole range (day-by-day iteration):

   - `python scripts/ga4_posthog_migrate.py --mode migrate-range --from 20241101 --to 20250827 --exclude ""`
   - Add `--include-intraday` to include the current day’s intraday tables on the final day.

   Notes:
   - Uses `historical_migration=true` so data is marked as historical.
   - Skips GA4 noise events by default (like `session_start`, `first_visit`).
   - Use `--start` and `--end` to adjust date range.

Command Reference

- Common flags:
  - `--start YYYYMMDD` and `--end YYYYMMDD` (override `.env`)
  - `--limit N` limit rows per run
  - `--exclude event1,event2` comma-separated list to skip by `event_name`
  - `--dataset` override dataset (defaults from `.env`)
  - `--project` override project (defaults from `.env`)

Safety Tips

- Start with `--mode test` then `--mode dry-run` before `--mode migrate`.
- Migrate in small batches and inspect results in PostHog.
- Keep a record of the date ranges already migrated to avoid duplicates.

Troubleshooting

- BigQuery auth errors: re-run `gcloud auth application-default login`.
 - Using local SDK: prefix commands with `./google-cloud-sdk/bin/` or run `source google-cloud-sdk/path.zsh.inc` for the shell session.
- Permissions: ensure your user has BigQuery Data Viewer on the dataset.

Monthly backfill (one month at a time)

Run these commands to migrate all events month-by-month. Adjust the range if you’ve already imported some days.

- November 2024:
  - `python scripts/ga4_posthog_migrate.py --mode migrate-range --from 20241101 --to 20241130 --exclude ""`
- December 2024:
  - `python scripts/ga4_posthog_migrate.py --mode migrate-range --from 20241201 --to 20241231 --exclude ""`
- January 2025:
  - `python scripts/ga4_posthog_migrate.py --mode migrate-range --from 20250101 --to 20250131 --exclude ""`
- February 2025:
  - `python scripts/ga4_posthog_migrate.py --mode migrate-range --from 20250201 --to 20250228 --exclude ""`
- March 2025:
  - `python scripts/ga4_posthog_migrate.py --mode migrate-range --from 20250301 --to 20250331 --exclude ""`
- April 2025:
  - `python scripts/ga4_posthog_migrate.py --mode migrate-range --from 20250401 --to 20250430 --exclude ""`
- May 2025:
  - `python scripts/ga4_posthog_migrate.py --mode migrate-range --from 20250501 --to 20250531 --exclude ""`
- June 2025:(DONE)
  - `python scripts/ga4_posthog_migrate.py --mode migrate-range --from 20250601 --to 20250630 --exclude ""`
- July 2025: (DONE)
  - `python scripts/ga4_posthog_migrate.py --mode migrate-range --from 20250701 --to 20250731 --exclude ""`
- August 2025 (example window before intraday import you ran): (DONE)
  - `python scripts/ga4_posthog_migrate.py --mode migrate-range --from 20250801 --to 20250823 --exclude ""`

Tip: Use `--include-intraday` only for the current day if you want near-real-time ingestion, then rerun that single day without `--include-intraday` tomorrow to finalize.

Daily ongoing import

Run these to keep PostHog up-to-date going forward.

- Finalized yesterday (recommended daily job):
  - macOS zsh: `python scripts/ga4_posthog_migrate.py --mode migrate-range --from $(date -v-1d +%Y%m%d) --to $(date -v-1d +%Y%m%d) --exclude ""`
  - Cross-platform (Python one-liner):
    - `python - <<'PY' \
from datetime import date, timedelta; d=(date.today()-timedelta(days=1)).strftime('%Y%m%d');
print(f"python scripts/ga4_posthog_migrate.py --mode migrate-range --from {d} --to {d} --exclude \"\"")
PY \
| bash`

- Optional intraday for today (near-real-time):
  - `python scripts/ga4_posthog_migrate.py --mode migrate-range --from $(date +%Y%m%d) --to $(date +%Y%m%d) --exclude "" --include-intraday`
  - Tomorrow, rerun today without `--include-intraday` to finalize.

Notes

- `--exclude ""` ensures we include all GA4 events (no default exclusions).
- `historical_migration=true` is already set; imported events are marked as historical.
- `$insert_id` is set for idempotency (safe to rerun days without dupes).
- Distinct IDs are derived from GA4 identifiers with sensible fallbacks; use `--missing-id-policy skip` to drop events with no usable ID.

Sunset Plan (Start Today → Switch Off GA)

If you’re sunsetting Google Analytics but want to keep importing GA4 data until the cutoff, start from today and run these until the sunset date.

- Immediately import today’s partial data (intraday):
  - `python scripts/ga4_posthog_migrate.py --mode migrate-range --from $(date +%Y%m%d) --to $(date +%Y%m%d) --exclude "" --include-intraday`

- Nightly finalize yesterday (recommended to schedule daily):
  - macOS zsh (run daily):
    - `python scripts/ga4_posthog_migrate.py --mode migrate-range --from $(date -v-1d +%Y%m%d) --to $(date -v-1d +%Y%m%d) --exclude ""`

- Optional: run intraday multiple times per day (e.g., hourly) to reduce lag, then the nightly job finalizes yesterday.

- On the final sunset day (last day GA4 is active):
  - Run the intraday import for that date during the day, then a final run without `--include-intraday` after the day completes:
    - `python scripts/ga4_posthog_migrate.py --mode migrate-range --from YYYYMMDD --to YYYYMMDD --exclude ""`

After sunset, ensure your app/website captures directly to PostHog SDKs so future data flows without GA4.
- PostHog auth errors: verify `PH_PROJECT_API_KEY` and `PH_HOST`.
- GA4 export cadence: if using daily export, use completed dates; intraday tables may be incomplete.

Using a second dataset for backfill (BigQuery Data Transfer)

If you’ve configured a GA4 BigQuery Data Transfer (Preview) to a new dataset (for example `analytics_transfer_property_id`) to backfill older days:

- Wait for the backfill to complete, then list available tables:
  - `python scripts/ga4_posthog_migrate.py --mode tables --project your-gcp-project-id --dataset analytics_transfer_property_id`

- Test a single day (example: 2025‑06‑28) without sending to PostHog:
  - `python scripts/ga4_posthog_migrate.py --mode test --project your-gcp-project-id --dataset analytics_transfer_property_id --start 20250628 --end 20250628 --limit 50 --exclude ""`

- Dry-run the conversion (preview transformed payloads):
  - `python scripts/ga4_posthog_migrate.py --mode dry-run --project your-gcp-project-id --dataset analytics_transfer_property_id --start 20250628 --end 20250628 --limit 20 --exclude ""`

- Migrate that single day to PostHog (all events):
  - `python scripts/ga4_posthog_migrate.py --mode migrate --project your-gcp-project-id --dataset analytics_transfer_property_id --start 20250628 --end 20250628 --exclude ""`

- Migrate a backfilled range (example: 2025‑06‑28 → 2024‑11‑01):
  - `python scripts/ga4_posthog_migrate.py --mode migrate-range --project your-gcp-project-id --dataset analytics_transfer_property_id --from 20250628 --to 20241101 --exclude ""`

Backfill convenience script

To make backfill runs simpler, use the wrapper script which presets the dataset
and includes all events by default:

- One day test (no send):
  - `python scripts/ga4_backfill_migrate.py --mode test --start 20250628 --end 20250628 --limit 50`
- One day migrate (all events):
  - `python scripts/ga4_backfill_migrate.py --mode migrate --start 20250628 --end 20250628`
- Range migrate (day-by-day):
  - `python scripts/ga4_backfill_migrate.py --mode migrate-range --from 20250628 --to 20241101`

Notes:
- The wrapper defaults to `BQ_DATASET_BACKFILL` (from `.env`) or `analytics_transfer_property_id`.
- You can still override with `--dataset` if needed.

Notes:
- Only migrate a given day from one dataset to avoid duplicate work (though `$insert_id` dedupes at PostHog ingestion).
- No `--include-intraday` is needed for past dates; it’s only for the current day.
