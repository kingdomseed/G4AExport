PostHog GA4 Migration Helper

This workspace contains a small, self-contained utility to:

- Test querying GA4 export data in BigQuery (Step 2)
- Convert GA4 events to PostHog schema and send them to PostHog (Step 3)

It follows PostHog's migration guide and is tailored to your dataset:
`device-streaming-00375e30.analytics_465735482`.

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
     - `GCP_PROJECT_ID`: `device-streaming-00375e30`
     - `BQ_DATASET`: `analytics_465735482`
     - `PH_PROJECT_API_KEY`: from your PostHog project settings
     - `PH_HOST`: `https://us.posthog.com` or `https://eu.posthog.com`
     - `START_DATE` / `END_DATE` in `YYYYMMDD` (date-sharded table suffixes)

4) Step 2 – Test querying GA4 in BigQuery:

   - `python scripts/ga4_posthog_migrate.py --mode test --limit 20`

   This prints sample events, confirms access, and shows distinct event names.

5) Step 3 – Convert and dry-run (no network to PostHog):

   - `python scripts/ga4_posthog_migrate.py --mode dry-run --limit 50`

   This converts to PostHog schema and prints a few converted payloads.

6) Step 3 – Send a small batch to PostHog:

   - `python scripts/ga4_posthog_migrate.py --mode migrate --limit 200`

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
- PostHog auth errors: verify `PH_PROJECT_API_KEY` and `PH_HOST`.
- GA4 export cadence: if using daily export, use completed dates; intraday tables may be incomplete.
