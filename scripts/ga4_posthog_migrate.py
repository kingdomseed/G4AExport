#!/usr/bin/env python3
import argparse
import os
import sys
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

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
    return ga_name


def to_timestamp(micros: Optional[int]) -> Optional[datetime]:
    if micros is None:
        return None
    try:
        return datetime.fromtimestamp(micros / 1_000_000)
    except Exception:
        return None


def build_query(project: str, dataset: str, start: str, end: str, exclude: List[str], limit: Optional[int]) -> str:
    table_prefix = env_str("TABLE_PREFIX", "events_")
    excludes = ", ".join([f"\"{e}\"" for e in exclude]) if exclude else ""
    where_excludes = f"AND event_name NOT IN ({excludes})" if excludes else ""
    limit_clause = f"LIMIT {int(limit)}" if limit else ""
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


def convert_and_optionally_send(rows: Iterable[Any], mode: str, ph: Optional[Posthog]):
    sent = 0
    previewed = 0
    for row in rows:
        d = row_to_dict(row)
        distinct_id = d.get("user_id") or d.get("user_pseudo_id") or "unknown"
        ph_event_name = map_event_name(d.get("event_name"))
        timestamp = to_timestamp(d.get("event_timestamp"))

        flat = flatten_row(d)
        properties = get_properties(flat)
        person_props = get_person_properties(d)
        if person_props:
            properties["$set"] = person_props

        if mode in ("dry-run", "test"):
            if previewed < 5:
                print({
                    "distinct_id": distinct_id,
                    "event": ph_event_name,
                    "timestamp": timestamp.isoformat() if timestamp else None,
                    "properties": {k: properties[k] for k in list(properties.keys())[:8]},
                })
                previewed += 1
        elif mode == "migrate" and ph is not None:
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


def main():
    load_dotenv()
    parser = argparse.ArgumentParser(description="GA4 → PostHog migration helper")
    parser.add_argument("--mode", choices=["tables", "test", "dry-run", "migrate"], default="test")
    parser.add_argument("--project", default=env_str("GCP_PROJECT_ID"))
    parser.add_argument("--dataset", default=env_str("BQ_DATASET"))
    parser.add_argument("--start", default=env_str("START_DATE"))
    parser.add_argument("--end", default=env_str("END_DATE"))
    parser.add_argument("--limit", type=int, default=int(env_str("LIMIT", "0") or 0))
    parser.add_argument("--exclude", default=env_str("EXCLUDE_EVENT_NAMES", ",".join(DEFAULT_EXCLUDES)))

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

    sql = build_query(args.project, args.dataset, args.start, args.end, exclude, args.limit)
    rows = run_query(client, sql)

    if args.mode == "test":
        summarize_events(rows)
        return

    ph = None
    if args.mode == "migrate":
        if Posthog is None:
            print("[red]posthog lib not available[/red]
")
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

    convert_and_optionally_send(rows, args.mode, ph)


if __name__ == "__main__":
    main()
