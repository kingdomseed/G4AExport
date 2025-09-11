#!/usr/bin/env python3
import argparse
import os
import sys
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple
import hashlib

from dotenv import load_dotenv
from rich import print
from rich.table import Table

try:
    from google.cloud import bigquery
except Exception as e:
    bigquery = None  # defer error until runtime

try:
    from posthog import Posthog
except Exception:
    Posthog = None  # defer error until runtime


DEFAULT_EXCLUDES = {"session_start", "first_visit"}


def env_str(name: str, default: Optional[str] = None) -> Optional[str]:
    val = os.getenv(name)
    return val if val is not None and val != "" else default


def coalesce_value(value_dict: Dict[str, Any]) -> Any:
    """Given a GA4 value record with multiple typed fields, return the first non-null.

    GA4 event_params.user_properties.value has one of:
      - string_value
      - int_value
      - float_value
      - double_value
    """
    if not isinstance(value_dict, dict):
        return value_dict
    for k in ("string_value", "int_value", "float_value", "double_value", "value"):
        v = value_dict.get(k)
        if v is not None:
            return v
    return None


def get_record_key_value(param: Dict[str, Any]) -> Tuple[str, Any]:
    key = param.get("key")
    value_dict = param.get("value", {}) or {}
    value = coalesce_value(value_dict)
    return key, value


def flatten_row(row: Dict[str, Any]) -> Dict[str, Any]:
    flat: Dict[str, Any] = {}
    omitted_keys = {
        "event_date",
        "event_timestamp",
        "event_name",
        "event_bundle_sequence_id",
        "event_server_timestamp_offset",
        "user_id",
        "user_pseudo_id",
        "stream_id",
        "platform",
        "batch_event_index",
        "batch_page_id",
        "batch_ordering_id",
        "session_traffic_source_last_click",
    }

    for key, value in row.items():
        if value is None:
            continue
        if key in omitted_keys:
            continue
        if key in ("user_properties", "user_first_touch_timestamp", "user_ltv"):
            continue  # handled separately
        if key in ("event_params", "items") and isinstance(value, Iterable):
            # GA4 arrays of records
            for param in value:
                if not isinstance(param, dict):
                    continue
                rkey, rvalue = get_record_key_value(param)
                if rkey is None:
                    continue
                flat[rkey] = rvalue
            continue
        if key in (
            "privacy_info",
            "device",
            "geo",
            "app_info",
            "collected_traffic_source",
            "traffic_source",
            "event_dimensions",
            "ecommerce",
            "web_info",
        ) and isinstance(value, dict):
            for sub_key, sub_val in value.items():
                if isinstance(sub_val, dict):
                    for sub_sub_key, sub_sub_val in sub_val.items():
                        flat[f"{sub_key}.{sub_sub_key}"] = sub_sub_val
                else:
                    flat[sub_key] = sub_val
            continue

        flat[key] = value

    return flat


def get_person_properties(row: Dict[str, Any]) -> Dict[str, Any]:
    props: Dict[str, Any] = {}
    user_properties = row.get("user_properties") or []
    if isinstance(user_properties, Iterable):
        for prop in user_properties:
            if not isinstance(prop, dict):
                continue
            k, v = get_record_key_value(prop)
            if k is not None and v is not None:
                props[k] = v
    uft = row.get("user_first_touch_timestamp")
    if uft is not None:
        props["user_first_touch_timestamp"] = uft
    ultv = row.get("user_ltv")
    if ultv is not None:
        props["user_ltv"] = ultv
    return props


def get_user_property(row: Dict[str, Any], key: str) -> Any:
    """Fetch a single user property value by key from GA4 user_properties."""
    up = row.get("user_properties") or []
    if isinstance(up, Iterable):
        for prop in up:
            if isinstance(prop, dict) and prop.get("key") == key:
                return coalesce_value(prop.get("value", {}))
    return None


KEY_MAPPING = {
    "page_title": "title",
    "page_location": "$current_url",
    "page_referrer": "$referrer",
    "category": "$device_type",
    "operating_system": "$os",
    "operating_system_version": "$os_version",
    "language": "$browser_language",
    "web_info.browser": "$browser",
    "web_info.browser_version": "$browser_version",
    "web_info.hostname": "$host",
    "city": "$geoip_city_name",
    "country": "$geoip_country_name",
    "continent": "$geoip_continent_name",
    "region": "$geoip_subdivision_1_name",
    # Mobile app-friendly mappings
    "firebase_screen": "$screen_name",
    "app_version": "$app_version",
    # Traffic / UTM-like mappings from GA4 export
    "traffic_source.source": "$utm_source",
    "traffic_source.medium": "$utm_medium",
    "traffic_source.name": "$utm_campaign",
    "collected_traffic_source.gclid": "$gclid",
    "collected_traffic_source.dclid": "$dclid",
    "collected_traffic_source.wbraid": "$wbraid",
    "collected_traffic_source.gbraid": "$gbraid",
}


def get_properties(flat_row: Dict[str, Any]) -> Dict[str, Any]:
    props: Dict[str, Any] = {}
    omitted_keys = {
        "event_date",
        "event_timestamp",
        "event_name",
        "event_bundle_sequence_id",
        "event_server_timestamp_offset",
        "user_id",
        "user_pseudo_id",
        "stream_id",
        "platform",
        "batch_event_index",
        "batch_page_id",
        "batch_ordering_id",
        "session_traffic_source_last_click",
    }
    for k, v in flat_row.items():
        if v is None or k in omitted_keys:
            continue
        if v in ("(not provided)", "(not set)"):
            continue
        mapped = KEY_MAPPING.get(k)
        if mapped:
            props[mapped] = v
        else:
            props[k] = v
    return props


def map_event_name(ga_name: Optional[str]) -> Optional[str]:
    if ga_name is None:
        return None
    if ga_name == "page_view":
        return "$pageview"
    if ga_name == "user_engagement":
        return "$autocapture"
    if ga_name == "screen_view":
        return "$screen"
    if ga_name == "first_open":
        return "Application Installed"
    if ga_name == "app_update":
        return "Application Updated"
    if ga_name == "app_open":
        return "Application Opened"
    return ga_name


def to_timestamp(micros: Optional[int]) -> Optional[datetime]:
    if micros is None:
        return None
    try:
        return datetime.fromtimestamp(micros / 1_000_000)
    except Exception:
        return None


def build_query(project: str, dataset: str, start: str, end: str, exclude: List[str], limit: Optional[int], include_intraday: bool = False) -> str:
    table_prefix = env_str("TABLE_PREFIX", "events_")
    excludes = ", ".join([f"\"{e}\"" for e in exclude]) if exclude else ""
    where_excludes = f"AND event_name NOT IN ({excludes})" if excludes else ""
    limit_clause = f"LIMIT {int(limit)}" if limit else ""
    if include_intraday:
        query = f"""
            (
                SELECT * FROM `{project}.{dataset}.{table_prefix}*`
                WHERE _TABLE_SUFFIX BETWEEN '{start}' AND '{end}'
                {where_excludes}
            )
            UNION ALL
            (
                SELECT * FROM `{project}.{dataset}.events_intraday_*`
                WHERE _TABLE_SUFFIX BETWEEN '{start}' AND '{end}'
                {where_excludes}
            )
            {limit_clause}
        """
    else:
        query = f"""
            SELECT *
            FROM `{project}.{dataset}.{table_prefix}*`
            WHERE _TABLE_SUFFIX BETWEEN '{start}' AND '{end}'
            {where_excludes}
            {limit_clause}
        """
    return "\n".join(line.rstrip() for line in query.splitlines() if line.strip())


def ensure_libs(mode: str):
    if bigquery is None:
        print("[red]google-cloud-bigquery is not installed. Run: pip install -r requirements.txt[/red]")
        sys.exit(2)
    if mode == "migrate" and Posthog is None:
        print("[red]posthog is not installed. Run: pip install -r requirements.txt[/red]")
        sys.exit(2)


def run_query(client: "bigquery.Client", sql: str):
    print(f"[cyan]Running BigQuery...[/cyan]\n{sql}")
    job = client.query(sql)
    return job.result()


def row_to_dict(row: Any) -> Dict[str, Any]:
    if isinstance(row, dict):
        return row
    try:
        return dict(row)
    except Exception:
        # Fallback: access fields by keys
        out = {}
        for field in row.keys():
            out[field] = row.get(field)
        return out


def summarize_events(rows: Iterable[Dict[str, Any]], limit_preview: int = 10):
    counts: Dict[str, int] = {}
    preview: List[Tuple[str, str]] = []
    n = 0
    for row in rows:
        d = row_to_dict(row)
        name = d.get("event_name")
        counts[name] = counts.get(name, 0) + 1
        if n < limit_preview:
            preview.append((str(d.get("event_date")), str(name)))
        n += 1
    table = Table(title="Event name sample counts (approx)")
    table.add_column("event_name")
    table.add_column("count")
    for k, v in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:20]:
        table.add_row(str(k), str(v))
    print(table)
    if preview:
        table2 = Table(title="Preview")
        table2.add_column("event_date")
        table2.add_column("event_name")
        for d, n in preview:
            table2.add_row(d, n)
        print(table2)


def _hash_distinct_id(seed_parts: List[Any]) -> str:
    data = "|".join(str(p) for p in seed_parts if p is not None)
    return hashlib.sha256(data.encode("utf-8")).hexdigest()[:32]


def compute_distinct_id(d: Dict[str, Any], flat: Dict[str, Any], missing_policy: str = "hash") -> Optional[str]:
    # Preferred IDs
    for k in ("user_id", "user_pseudo_id"):
        v = d.get(k)
        if v:
            return str(v)
    # Common mobile identifiers
    app_info = d.get("app_info") or {}
    device = d.get("device") or {}
    candidates = [
        app_info.get("app_instance_id"),
        device.get("advertising_id"),
        device.get("vendor_id"),
        flat.get("app_instance_id"),
    ]
    for v in candidates:
        if v:
            return str(v)

    if missing_policy == "skip":
        return None
    if missing_policy == "literal-unknown":
        return "unknown"

    # Hash policy: build a stable-ish seed from app + device + session
    ga_session_id = flat.get("ga_session_id") or get_user_property(d, "ga_session_id")
    seed = [
        app_info.get("id"),  # bundle id/package
        app_info.get("firebase_app_id"),
        device.get("mobile_os_hardware_model") or device.get("mobile_model_name"),
        ga_session_id,
    ]
    # If still too weak, add timestamp and event_name as last resort
    if not any(seed):
        seed.extend([d.get("event_timestamp"), d.get("event_name")])
    return _hash_distinct_id(seed)


def convert_and_optionally_send(rows: Iterable[Any], mode: str, ph: Optional[Posthog], missing_id_policy: str = "hash"):
    sent = 0
    previewed = 0
    skipped = 0
    for row in rows:
        d = row_to_dict(row)
        flat = flatten_row(d)
        distinct_id = compute_distinct_id(d, flat, missing_policy=missing_id_policy)
        ph_event_name = map_event_name(d.get("event_name"))
        timestamp = to_timestamp(d.get("event_timestamp"))
        properties = get_properties(flat)
        # Add $insert_id for idempotency (dedupe) in PostHog
        if distinct_id and d.get("event_timestamp"):
            insert_id_seed = f"{distinct_id}|{d.get('event_name')}|{d.get('event_timestamp')}"
            properties["$insert_id"] = hashlib.sha256(insert_id_seed.encode("utf-8")).hexdigest()[:32]
        person_props = get_person_properties(d)
        if person_props:
            properties["$set"] = person_props

        if mode in ("dry-run", "test"):
            if previewed < 5:
                print({
                    "distinct_id": distinct_id or "<skipped>",
                    "event": ph_event_name,
                    "timestamp": timestamp.isoformat() if timestamp else None,
                    "properties": {k: properties[k] for k in list(properties.keys())[:8]},
                })
                previewed += 1
        elif mode == "migrate" and ph is not None:
            if not distinct_id:
                skipped += 1
                continue
            ph.capture(
                distinct_id=distinct_id,
                event=ph_event_name,
                properties=properties,
                timestamp=timestamp,
            )
            sent += 1
    if mode == "migrate" and ph is not None:
        ph.flush()
        print(f"[green]Sent {sent} events to PostHog[/green]")
        if skipped:
            print(f"[yellow]Skipped {skipped} events due to missing distinct_id (policy={missing_id_policy})[/yellow]")


def main():
    load_dotenv()
    parser = argparse.ArgumentParser(description="GA4 → PostHog migration helper")
    parser.add_argument("--mode", choices=[
        "tables",
        "ids",
        "events-summary",
        "test",
        "dry-run",
        "migrate",
        "migrate-range",
        "ph-scan",
        "verify-yesterday",
        # New discovery/diff helpers
        "bq-days",
        "ph-days",
        "find-gaps",
    ], default="test")
    parser.add_argument("--project", default=env_str("GCP_PROJECT_ID"))
    parser.add_argument("--dataset", default=env_str("BQ_DATASET"))
    parser.add_argument("--start", default=env_str("START_DATE"))
    parser.add_argument("--end", default=env_str("END_DATE"))
    parser.add_argument("--limit", type=int, default=int(env_str("LIMIT", "0") or 0))
    parser.add_argument("--exclude", default=env_str("EXCLUDE_EVENT_NAMES", ",".join(DEFAULT_EXCLUDES)))
    parser.add_argument("--include-intraday", action="store_true", help="Include events_intraday_* tables as well")
    parser.add_argument("--missing-id-policy", choices=["hash", "skip", "literal-unknown"], default="hash",
                        help="What to do when no stable identifier is found")
    # Range migration controls
    parser.add_argument("--from", dest="from_date", help="Start date (YYYYMMDD) for migrate-range")
    parser.add_argument("--to", dest="to_date", help="End date (YYYYMMDD) for migrate-range")
    # PostHog query options
    parser.add_argument("--ph-pat", default=env_str("PH_PERSONAL_API_KEY"), help="PostHog Personal API token for HogQL queries")
    parser.add_argument("--ph-project", default=env_str("PH_PROJECT_ID"), help="PostHog Project ID for queries")

    args = parser.parse_args()
    if not args.project or not args.dataset or not args.start or not args.end:
        print("[red]Missing required configuration. Set .env or flags: --project, --dataset, --start, --end[/red]")
        sys.exit(2)

    exclude = [e.strip() for e in (args.exclude or "").split(",") if e.strip()]
    ensure_libs(args.mode)

    client = bigquery.Client(project=args.project)
    if args.mode == "tables":
        sql = f"SELECT table_id FROM `{args.project}.{args.dataset}.__TABLES__` WHERE STARTS_WITH(table_id, 'events_') ORDER BY table_id DESC"
        rows = run_query(client, sql)
        print("Available events tables:")
        for r in rows:
            d = row_to_dict(r)
            print(" -", d.get("table_id"))
        return

    # Helper: list BigQuery day counts within range
    if args.mode == "bq-days":
        start = args.start
        end = args.end
        if not start or not end:
            print("[red]--start and --end required[/red]")
            sys.exit(2)
        table_prefix = env_str("TABLE_PREFIX", "events_")
        exclude = [e.strip() for e in (args.exclude or "").split(",") if e.strip()]
        excludes = ", ".join([f'"{e}"' for e in exclude]) if exclude else ""
        where_excludes = f"AND event_name NOT IN ({excludes})" if excludes else ""
        union_intraday = ""
        if args.include_intraday:
            union_intraday = f"""
            UNION ALL
            SELECT _TABLE_SUFFIX AS day, COUNT(1) AS c
            FROM `{args.project}.{args.dataset}.events_intraday_*`
            WHERE _TABLE_SUFFIX BETWEEN '{start}' AND '{end}'
              {where_excludes}
            GROUP BY day
            """
        sql = f"""
            SELECT day, SUM(c) as c FROM (
              SELECT _TABLE_SUFFIX AS day, COUNT(1) AS c
              FROM `{args.project}.{args.dataset}.{table_prefix}*`
              WHERE _TABLE_SUFFIX BETWEEN '{start}' AND '{end}'
                {where_excludes}
              GROUP BY day
              {union_intraday}
            )
            GROUP BY day
            ORDER BY day
        """
        rows = run_query(client, "\n".join(l.strip() for l in sql.splitlines() if l.strip()))
        out = {}
        for r in rows:
            d = row_to_dict(r)
            out[str(d.get("day"))] = int(d.get("c") or 0)
        print(out)
        return

    if args.mode == "ids":
        # Coverage of identifier fields for selected date range
        sql = f"""
            SELECT
              COUNT(1) as total,
              COUNTIF(user_id IS NOT NULL) as user_id_present,
              COUNTIF(user_pseudo_id IS NOT NULL) as user_pseudo_id_present
            FROM `{args.project}.{args.dataset}.events_*`
            WHERE _TABLE_SUFFIX BETWEEN '{args.start}' AND '{args.end}'
        """
        rows = run_query(client, sql)
        for r in rows:
            d = row_to_dict(r)
            print({k: d.get(k) for k in ("total", "user_id_present", "user_pseudo_id_present")})

        # Show a few rows where pseudo is NULL, to inspect other candidates
        sql2 = f"""
            SELECT event_name, event_timestamp, app_info, device, user_properties, event_params
            FROM `{args.project}.{args.dataset}.events_*`
            WHERE _TABLE_SUFFIX BETWEEN '{args.start}' AND '{args.end}'
              AND user_pseudo_id IS NULL
            LIMIT 5
        """
        null_rows = run_query(client, sql2)
        print("Sample rows with NULL user_pseudo_id (if any):")
        for r in null_rows:
            print(row_to_dict(r))
        return

    sql = build_query(args.project, args.dataset, args.start, args.end, exclude, args.limit, include_intraday=args.include_intraday)
    rows = run_query(client, sql)

    if args.mode == "test":
        summarize_events(rows)
        return

    ph = None
    if args.mode == "migrate":
        if Posthog is None:
            print("[red]posthog lib not available[/red]\n")
            sys.exit(2)
        ph_api_key = env_str("PH_PROJECT_API_KEY")
        ph_host = env_str("PH_HOST")
        if not ph_api_key or not ph_host:
            print("[red]PH_PROJECT_API_KEY and PH_HOST must be set in environment or .env[/red]")
            sys.exit(2)
        ph = Posthog(
            ph_api_key,
            host=ph_host,
            debug=True,
            historical_migration=True,
        )
    if args.mode == "events-summary":
        summarize_events(rows)
        return

    if args.mode == "migrate-range":
        start = args.from_date or args.start
        end = args.to_date or args.end
        if not start or not end:
            print("[red]--from/--to or --start/--end required[/red]")
            sys.exit(2)
        sd = datetime.strptime(start, "%Y%m%d").date()
        ed = datetime.strptime(end, "%Y%m%d").date()
        day = sd
        while day <= ed:
            ds = day.strftime("%Y%m%d")
            print(f"[cyan]Migrating {ds}[/cyan]")
            day_sql = build_query(args.project, args.dataset, ds, ds, exclude, None, include_intraday=(args.include_intraday and day == ed))
            day_rows = run_query(client, day_sql)
            if Posthog is None:
                print("[red]posthog lib not available[/red]")
                sys.exit(2)
            if ph is None:
                ph_api_key = env_str("PH_PROJECT_API_KEY")
                ph_host = env_str("PH_HOST")
                ph = Posthog(ph_api_key, host=ph_host, debug=True, historical_migration=True)
            convert_and_optionally_send(day_rows, "migrate", ph, missing_id_policy=args.missing_id_policy)
            day = day.fromordinal(day.toordinal() + 1)
        return

    if args.mode == "ph-scan":
        pat = args.ph_pat
        proj = args.ph_project
        def _valid_pat(p: Optional[str]) -> bool:
            if not p:
                return False
            # Treat placeholder values as invalid
            if "xxx" in p:
                return False
            return p.startswith("phx_") and len(p) > 20

        if not _valid_pat(pat) or not proj:
            print("[red]No valid PostHog Personal API Key provided. ph-scan is optional and only used for sanity checks.[/red]")
            print("Set PH_PERSONAL_API_KEY in .env or pass --ph-pat to run ph-scan.")
            sys.exit(2)
        import requests
        host = env_str("PH_HOST", "https://us.posthog.com").rstrip("/")
        def hogql(q: str):
            resp = requests.post(
                f"{host}/api/projects/{proj}/query",
                headers={"Authorization": f"Bearer {pat}"},
                json={"query": {"kind": "HogQLQuery", "query": q}},
                timeout=60,
            )
            resp.raise_for_status()
            return resp.json()

        q = f"""
        SELECT event, count() as c
        FROM events
        WHERE timestamp >= toDateTime('{args.start} 00:00:00') AND timestamp < toDateTime('{args.end} 23:59:59')
        GROUP BY event
        ORDER BY c DESC
        LIMIT 50
        """
        print(hogql(q))
        return

    # Helper: list PostHog per-day counts in range
    if args.mode == "ph-days":
        pat = args.ph_pat
        proj = args.ph_project
        def _valid_pat(p: Optional[str]) -> bool:
            if not p:
                return False
            if "xxx" in p:
                return False
            return p.startswith("phx_") and len(p) > 20
        if not _valid_pat(pat) or not proj:
            print("[red]No valid PostHog Personal API Key provided. ph-days requires a PAT to query HogQL.[/red]")
            print("Set PH_PERSONAL_API_KEY in .env or pass --ph-pat.")
            sys.exit(2)
        import requests
        host = env_str("PH_HOST", "https://us.posthog.com").rstrip("/")
        start = args.start.replace("-", "") if args.start else None
        end = args.end.replace("-", "") if args.end else None
        if not start or not end:
            print("[red]--start and --end required (YYYYMMDD)[/red]")
            sys.exit(2)
        # Expand to full datetime window
        start_dt = f"{start[:4]}-{start[4:6]}-{start[6:8]} 00:00:00"
        end_dt = f"{end[:4]}-{end[4:6]}-{end[6:8]} 23:59:59"
        q = f"""
        SELECT formatDateTime(timestamp, '%Y%m%d') AS day, count() AS c
        FROM events
        WHERE timestamp >= toDateTime('{start_dt}') AND timestamp <= toDateTime('{end_dt}')
        GROUP BY day
        ORDER BY day
        """
        resp = requests.post(
            f"{host}/api/projects/{proj}/query",
            headers={"Authorization": f"Bearer {pat}"},
            json={"query": {"kind": "HogQLQuery", "query": q}},
            timeout=60,
        )
        resp.raise_for_status()
        data = resp.json()
        # Expect { 'results': [[day, c], ...] } shape
        rows = data.get("results") or []
        out = {str(day): int(c) for day, c in rows}
        print(out)
        return

    # Helper: diff BigQuery vs PostHog days and suggest migrate commands
    if args.mode == "find-gaps":
        start = args.from_date or args.start
        end = args.to_date or args.end
        if not start or not end:
            print("[red]--from/--to or --start/--end required (YYYYMMDD)[/red]")
            sys.exit(2)
        # 1) BigQuery day counts
        table_prefix = env_str("TABLE_PREFIX", "events_")
        exclude = [e.strip() for e in (args.exclude or "").split(",") if e.strip()]
        excludes = ", ".join([f'"{e}"' for e in exclude]) if exclude else ""
        where_excludes = f"AND event_name NOT IN ({excludes})" if excludes else ""
        union_intraday = ""
        if args.include_intraday:
            union_intraday = f"""
            UNION ALL
            SELECT _TABLE_SUFFIX AS day, COUNT(1) AS c
            FROM `{args.project}.{args.dataset}.events_intraday_*`
            WHERE _TABLE_SUFFIX BETWEEN '{start}' AND '{end}'
              {where_excludes}
            GROUP BY day
            """
        bq_sql = f"""
            SELECT day, SUM(c) as c FROM (
              SELECT _TABLE_SUFFIX AS day, COUNT(1) AS c
              FROM `{args.project}.{args.dataset}.{table_prefix}*`
              WHERE _TABLE_SUFFIX BETWEEN '{start}' AND '{end}'
                {where_excludes}
              GROUP BY day
              {union_intraday}
            )
            GROUP BY day
            ORDER BY day
        """
        bq_rows = run_query(client, "\n".join(l.strip() for l in bq_sql.splitlines() if l.strip()))
        bq_days = {str(row_to_dict(r).get("day")): int(row_to_dict(r).get("c") or 0) for r in bq_rows}

        # 2) PostHog per-day counts
        pat = args.ph_pat
        proj = args.ph_project
        def _valid_pat(p: Optional[str]) -> bool:
            if not p:
                return False
            if "xxx" in p:
                return False
            return p.startswith("phx_") and len(p) > 20
        if not _valid_pat(pat) or not proj:
            print("[yellow]No valid PostHog PAT. We'll assume zero for PH and print all BQ days as pending.[/yellow]")
            ph_days = {}
        else:
            import requests
            host = env_str("PH_HOST", "https://us.posthog.com").rstrip("/")
            start_dt = f"{start[:4]}-{start[4:6]}-{start[6:8]} 00:00:00"
            end_dt = f"{end[:4]}-{end[4:6]}-{end[6:8]} 23:59:59"
            q = f"""
            SELECT formatDateTime(timestamp, '%Y%m%d') AS day, count() AS c
            FROM events
            WHERE timestamp >= toDateTime('{start_dt}') AND timestamp <= toDateTime('{end_dt}')
            GROUP BY day
            ORDER BY day
            """
            resp = requests.post(
                f"{host}/api/projects/{proj}/query",
                headers={"Authorization": f"Bearer {pat}"},
                json={"query": {"kind": "HogQLQuery", "query": q}},
                timeout=60,
            )
            resp.raise_for_status()
            data = resp.json()
            rows = data.get("results") or []
            ph_days = {str(day): int(c) for day, c in rows}

        # 3) Compute gaps
        pending = sorted([d for d, c in bq_days.items() if (c > 0 and int(ph_days.get(d, 0)) == 0)])
        extra = sorted([d for d, c in ph_days.items() if d not in bq_days])
        print({
            "range": {"from": start, "to": end},
            "bq_days": len(bq_days),
            "ph_days": len(ph_days),
            "pending_days": pending,
            "extra_in_ph": extra,
        })

        # 4) Suggest contiguous migrate-range commands for pending days
        def contiguous_ranges(days: List[str]) -> List[Tuple[str, str]]:
            if not days:
                return []
            # Expect format YYYYMMDD
            from datetime import datetime, timedelta
            fmt = "%Y%m%d"
            dates = [datetime.strptime(d, fmt).date() for d in sorted(days)]
            ranges: List[Tuple[str, str]] = []
            start_d = dates[0]
            prev = dates[0]
            for dt in dates[1:]:
                if (dt - prev).days == 1:
                    prev = dt
                    continue
                ranges.append((start_d.strftime(fmt), prev.strftime(fmt)))
                start_d = dt
                prev = dt
            ranges.append((start_d.strftime(fmt), prev.strftime(fmt)))
            return ranges

        ranges = contiguous_ranges(pending)
        if ranges:
            print("Suggested migrate-range commands for gaps:")
            for rs, re in ranges:
                intraday_flag = " --include-intraday" if args.include_intraday and re == end else ""
                print(f"python scripts/ga4_posthog_migrate.py --mode migrate-range --from {rs} --to {re} --exclude \"\"{intraday_flag}")
        else:
            print("[green]No gaps detected in the provided range.[/green]")
        return

    if args.mode == "verify-yesterday":
        pat = args.ph_pat
        proj = args.ph_project
        def _valid_pat(p: Optional[str]) -> bool:
            if not p:
                return False
            if "xxx" in p:
                return False
            return p.startswith("phx_") and len(p) > 20
        if not _valid_pat(pat) or not proj:
            print("[red]No valid PostHog Personal API Key provided. verify-yesterday is optional and only used for sanity checks.[/red]")
            print("Set PH_PERSONAL_API_KEY in .env or pass --ph-pat to run verify-yesterday.")
            sys.exit(2)
        import requests
        from datetime import date, timedelta
        y = date.today() - timedelta(days=1)
        start = y.strftime("%Y-%m-%d")
        end = y.strftime("%Y-%m-%d")
        host = env_str("PH_HOST", "https://us.posthog.com").rstrip("/")
        def hogql(q: str):
            resp = requests.post(
                f"{host}/api/projects/{proj}/query",
                headers={"Authorization": f"Bearer {pat}"},
                json={"query": {"kind": "HogQLQuery", "query": q}},
                timeout=60,
            )
            resp.raise_for_status()
            return resp.json()
        q = f"""
        SELECT event, count() as c
        FROM events
        WHERE timestamp >= toDateTime('{start} 00:00:00') AND timestamp < toDateTime('{end} 23:59:59')
        GROUP BY event
        ORDER BY c DESC
        LIMIT 50
        """
        print(hogql(q))
        return

    convert_and_optionally_send(rows, args.mode, ph, missing_id_policy=args.missing_id_policy)


if __name__ == "__main__":
    main()
