# Copilot Instructions for G4AExport

## Project Overview
This utility migrates Google Analytics 4 (GA4) export data from BigQuery to PostHog, following PostHog's migration guide. It supports both testing and production migration, with options for dry-run, event filtering, and backfill from alternate datasets.

## Key Components
- `scripts/ga4_posthog_migrate.py`: Main migration script. Handles querying BigQuery, transforming GA4 events to PostHog schema, and sending to PostHog.
- `scripts/ga4_backfill_migrate.py`: Wrapper for backfill migrations using a secondary dataset.
- `requirements.txt`: Python dependencies.
- `.env`: Required for credentials and configuration. See `.env.example` for fields.

## Developer Workflows
- **Setup**: Use Python 3.9+, create a virtualenv, install dependencies, and configure `.env`.
- **Google Cloud SDK**: Use local repo-pinned SDK (`scripts/gcloud`) or Homebrew. Authenticate with `gcloud auth login` and `gcloud auth application-default login`.
- **Testing**: Run migration scripts in `--mode test` or `--mode dry-run` before actual migration.
- **Migration**: Use `--mode migrate` or `--mode migrate-range` for production runs. Use `--include-intraday` for near-real-time ingestion.
- **Backfill**: Use `ga4_backfill_migrate.py` for alternate datasets. Defaults to `BQ_DATASET_BACKFILL` from `.env`.

## Command Patterns
- All scripts accept flags for project, dataset, date range, event exclusion, and limits. Example:
  ```sh
  python scripts/ga4_posthog_migrate.py --mode migrate-range --from 20241101 --to 20250827 --exclude ""
  ```
- Use `--exclude ""` to include all events (no default exclusions).
- Use `--include-intraday` only for current day imports.
- `$insert_id` is set for idempotency; safe to rerun days without duplicates.

## Conventions & Patterns
- **Event Filtering**: By default, noise events (e.g., `session_start`, `first_visit`) are excluded unless `--exclude ""` is used.
- **Historical Migration**: All imported events are marked as historical (`historical_migration=true`).
- **Distinct IDs**: Derived from GA4 identifiers with fallbacks. Use `--missing-id-policy skip` to drop events with no usable ID.
- **Safety**: Always start with test/dry-run modes and migrate in small batches.

## Integration Points
- **BigQuery**: Requires GCP credentials and correct dataset/project configuration.
- **PostHog**: Requires API key and host. Optionally, a Personal API Token for advanced queries.

## Troubleshooting
- BigQuery auth errors: Re-run `gcloud auth application-default login`.
- PostHog auth errors: Verify API key and host in `.env`.
- Permissions: Ensure BigQuery Data Viewer role on the dataset.

## Example Workflow
1. Test access:
   ```sh
   python scripts/ga4_posthog_migrate.py --mode test --limit 20
   ```
2. Dry-run conversion:
   ```sh
   python scripts/ga4_posthog_migrate.py --mode dry-run --limit 50
   ```
3. Migrate batch:
   ```sh
   python scripts/ga4_posthog_migrate.py --mode migrate --limit 200
   ```
4. Migrate full range:
   ```sh
   python scripts/ga4_posthog_migrate.py --mode migrate-range --from 20241101 --to 20250827 --exclude ""
   ```

## References
- See `README.md` for full command reference and troubleshooting tips.
- Key scripts: `scripts/ga4_posthog_migrate.py`, `scripts/ga4_backfill_migrate.py`.
- Configuration: `.env`, `requirements.txt`.

---

**Feedback requested:** Please review for missing or unclear sections. Suggest improvements for agent productivity or clarify any project-specific patterns not covered above.
