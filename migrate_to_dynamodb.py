"""
Safe, Idempotent SQLite -> DynamoDB Migration Script

Features:
- Opens coldchain.db in READ-ONLY mode so your existing SQLite database
  can NEVER be modified or deleted.
- Uses deterministic keys built from each SQLite row's timestamp + ID,
  plus DynamoDB ConditionExpression='attribute_not_exists(...)' so running
  this script multiple times NEVER creates duplicate records.
- Defaults to --dry-run (prints counts without writing anything to AWS).

Usage:
  1. Preview what will be migrated (safe, writes nothing):
       python migrate_to_dynamodb.py

  2. Run the actual migration after setting AWS env vars and creating tables:
       python migrate_to_dynamodb.py --execute
"""

import argparse
import os
import sqlite3
import sys

from botocore.exceptions import ClientError
from dotenv import load_dotenv

load_dotenv()

import dynamodb_db  # noqa: E402

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SQLITE_PATH = os.path.join(BASE_DIR, "coldchain.db")


def open_sqlite_readonly(db_path):
    """Open SQLite in strict read-only URI mode."""
    abs_path = os.path.abspath(db_path).replace("\\", "/")
    conn = sqlite3.connect(f"file:{abs_path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def _put_if_absent(table, item, key_name):
    """Insert an item only if its key does not already exist (returns True if inserted)."""
    try:
        table.put_item(
            Item=item,
            ConditionExpression=f"attribute_not_exists({key_name})",
        )
        return True
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            return False
        raise


def migrate(sqlite_path=DEFAULT_SQLITE_PATH, execute=False, resource=None):
    """
    Read all 4 tables from SQLite and (when execute=True) copy any missing
    records into DynamoDB without creating duplicates or touching SQLite.
    """
    if not os.path.exists(sqlite_path):
        raise FileNotFoundError(f"SQLite database not found: {sqlite_path}")

    conn = open_sqlite_readonly(sqlite_path)
    try:
        shipments = conn.execute("SELECT * FROM shipments ORDER BY id ASC").fetchall()
        readings = conn.execute("SELECT * FROM sensor_readings ORDER BY id ASC").fetchall()
        excursions = conn.execute("SELECT * FROM excursion_events ORDER BY id ASC").fetchall()
        audit_logs = conn.execute("SELECT * FROM audit_logs ORDER BY id ASC").fetchall()
    finally:
        conn.close()

    summary = {
        "mode": "EXECUTE" if execute else "DRY-RUN",
        "source_counts": {
            "shipments": len(shipments),
            "sensor_readings": len(readings),
            "excursion_events": len(excursions),
            "audit_logs": len(audit_logs),
        },
        "inserted": {"shipments": 0, "sensor_readings": 0, "excursion_events": 0, "audit_logs": 0},
        "skipped_existing": {"shipments": 0, "sensor_readings": 0, "excursion_events": 0, "audit_logs": 0},
    }

    if not execute:
        return summary

    ddb = dynamodb_db.get_dynamodb_resource(resource)
    ship_table = ddb.Table(dynamodb_db.SHIPMENTS_TABLE)
    read_table = ddb.Table(dynamodb_db.READINGS_TABLE)
    exc_table = ddb.Table(dynamodb_db.EXCURSIONS_TABLE)
    aud_table = ddb.Table(dynamodb_db.AUDIT_TABLE)

    medicine_by_id = {s["shipment_id"]: s["medicine_name"] for s in shipments}

    # 1. Shipments
    for s in shipments:
        item = {
            "shipment_id": s["shipment_id"],
            "medicine_name": s["medicine_name"],
            "source_location": s["source_location"],
            "destination": s["destination"],
            "dispatch_date": s["dispatch_date"],
            "expected_delivery_date": s["expected_delivery_date"],
            "min_temp": dynamodb_db._to_decimal(s["min_temp"]),
            "max_temp": dynamodb_db._to_decimal(s["max_temp"]),
            "status": s["status"],
            "created_at": s["created_at"],
        }
        if _put_if_absent(ship_table, item, "shipment_id"):
            summary["inserted"]["shipments"] += 1
        else:
            summary["skipped_existing"]["shipments"] += 1

    # 2. Sensor readings (deterministic key: recorded_at#sqlite-00000001)
    for r in readings:
        r_key = f"{r['recorded_at']}#sqlite-{int(r['id']):08d}"
        item = {
            "shipment_id": r["shipment_id"],
            "reading_key": r_key,
            "reading_id": int(r["id"]),
            "temperature": dynamodb_db._to_decimal(r["temperature"]),
            "humidity": dynamodb_db._to_decimal(r["humidity"]),
            "is_excursion": bool(r["is_excursion"]),
            "source": r["source"],
            "recorded_at": r["recorded_at"],
        }
        if _put_if_absent(read_table, item, "reading_key"):
            summary["inserted"]["sensor_readings"] += 1
        else:
            summary["skipped_existing"]["sensor_readings"] += 1

    # 3. Excursion events (deterministic key: started_at#sqlite-00000001)
    for e in excursions:
        e_key = f"{e['started_at']}#sqlite-{int(e['id']):08d}"
        item = {
            "shipment_id": e["shipment_id"],
            "event_key": e_key,
            "event_id": int(e["id"]),
            "medicine_name": medicine_by_id.get(e["shipment_id"], ""),
            "excursion_type": e["excursion_type"],
            "status": e["status"],
            "start_temp": dynamodb_db._to_decimal(e["start_temp"]),
            "peak_temp": dynamodb_db._to_decimal(e["peak_temp"]),
            "latest_temp": dynamodb_db._to_decimal(e["latest_temp"]),
            "permitted_min": dynamodb_db._to_decimal(e["permitted_min"]),
            "permitted_max": dynamodb_db._to_decimal(e["permitted_max"]),
            "started_at": e["started_at"],
            "last_reading_at": e["last_reading_at"],
            "resolved_at": e["resolved_at"],
            "resolved_temp": dynamodb_db._to_decimal(e["resolved_temp"]) if e["resolved_temp"] is not None else None,
            "duration_seconds": int(e["duration_seconds"] or 0),
            "reading_count": int(e["reading_count"] or 1),
        }
        if _put_if_absent(exc_table, item, "event_key"):
            summary["inserted"]["excursion_events"] += 1
        else:
            summary["skipped_existing"]["excursion_events"] += 1

    # 4. Audit logs (deterministic key: recorded_at#sqlite-00000001)
    for a in audit_logs:
        a_key = f"{a['recorded_at']}#sqlite-{int(a['id']):08d}"
        item = {
            "audit_partition": dynamodb_db.AUDIT_PARTITION_VALUE,
            "audit_key": a_key,
            "seq_id": int(a["id"]),
            "shipment_id": a["shipment_id"],
            "event_type": a["event_type"],
            "event_date": a["event_date"],
            "event_time": a["event_time"],
            "recorded_at": a["recorded_at"],
            "description": a["description"],
        }
        if _put_if_absent(aud_table, item, "audit_key"):
            summary["inserted"]["audit_logs"] += 1
        else:
            summary["skipped_existing"]["audit_logs"] += 1

    return summary


def main():
    parser = argparse.ArgumentParser(description="Safely migrate SQLite data into AWS DynamoDB.")
    parser.add_argument(
        "--execute",
        action="store_true",
        help="Actually write missing records to DynamoDB (omit for safe dry-run preview).",
    )
    parser.add_argument(
        "--sqlite-path",
        default=DEFAULT_SQLITE_PATH,
        help="Path to SQLite database (default: coldchain.db).",
    )
    args = parser.parse_args()

    result = migrate(sqlite_path=args.sqlite_path, execute=args.execute)
    print(f"Migration mode: {result['mode']}")
    print("Source SQLite row counts (coldchain.db opened read-only):")
    for table, count in result["source_counts"].items():
        print(f"  - {table}: {count}")

    if args.execute:
        print("\nMigration completed:")
        for table in result["source_counts"]:
            print(
                f"  - {table}: inserted={result['inserted'][table]}, "
                f"skipped_existing={result['skipped_existing'][table]}"
            )
    else:
        print("\nDry-run only — nothing was written to AWS DynamoDB.")
        print("Re-run with --execute once your AWS credentials and DynamoDB tables are ready.")


if __name__ == "__main__":
    main()
