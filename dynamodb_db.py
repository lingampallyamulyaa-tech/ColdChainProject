"""
Cold-Chain Excursion Detection and Regulatory Audit-Trail System
Module 7: AWS DynamoDB Backend Adapter (using Python Boto3)

Implements the exact same public interface as database.py so Flask and all
existing modules (Shipments, Monitoring, Excursions, Audit Trail, Reports)
work identically against either SQLite or AWS DynamoDB.

Security:
- Credentials are read strictly from environment variables (or a local .env file).
- NO AWS access keys or secrets are ever hardcoded here.
- Does NOT automatically create paid AWS resources when imported or started.
  Use `python setup_dynamodb.py --create-tables` explicitly when you are ready.
"""

import os
import sqlite3
import uuid
from datetime import datetime
from decimal import Decimal

import boto3
from boto3.dynamodb.conditions import Key
from botocore.exceptions import BotoCoreError, ClientError

# Reuse pure helper functions and constants from database.py (zero duplicated logic)
from database import (
    AUDIT_EVENT_TYPES,
    calc_duration_seconds,
    classify_temperature,
    format_duration,
)

# Read optional table name prefix from env (defaults to "coldchain_")
TABLE_PREFIX = os.environ.get("DYNAMODB_TABLE_PREFIX", "coldchain_")
SHIPMENTS_TABLE = f"{TABLE_PREFIX}shipments"
READINGS_TABLE = f"{TABLE_PREFIX}sensor_readings"
EXCURSIONS_TABLE = f"{TABLE_PREFIX}excursion_events"
AUDIT_TABLE = f"{TABLE_PREFIX}audit_logs"

# Fixed partition key used so all audit logs can be queried chronologically
AUDIT_PARTITION_VALUE = "AUDIT"


def get_aws_region():
    return (
        os.environ.get("AWS_DEFAULT_REGION")
        or os.environ.get("AWS_REGION")
        or "ap-south-1"
    )


def get_endpoint_url():
    endpoint = os.environ.get("DYNAMODB_ENDPOINT_URL", "").strip()
    return endpoint or None


def get_dynamodb_resource(resource_override=None):
    """
    Create a Boto3 DynamoDB resource using standard environment credentials:
      - AWS_ACCESS_KEY_ID
      - AWS_SECRET_ACCESS_KEY
      - AWS_SESSION_TOKEN (optional)
      - AWS_DEFAULT_REGION / AWS_REGION
      - DYNAMODB_ENDPOINT_URL (optional, for DynamoDB Local)
    """
    if resource_override is not None:
        return resource_override

    kwargs = {"region_name": get_aws_region()}
    endpoint = get_endpoint_url()
    if endpoint:
        kwargs["endpoint_url"] = endpoint
    return boto3.resource("dynamodb", **kwargs)


def _to_decimal(value):
    """Convert floats/ints cleanly to Decimal because DynamoDB rejects raw floats."""
    if value is None:
        return None
    if isinstance(value, Decimal):
        return value
    if isinstance(value, bool):
        return int(value)
    return Decimal(str(value))


def _from_decimal(obj):
    """Recursively convert DynamoDB Decimals back into standard Python ints/floats."""
    if isinstance(obj, list):
        return [_from_decimal(item) for item in obj]
    if isinstance(obj, dict):
        return {k: _from_decimal(v) for k, v in obj.items()}
    if isinstance(obj, Decimal):
        if obj % 1 == 0:
            return int(obj)
        return float(obj)
    return obj


def _split_timestamp(ts_str):
    text = str(ts_str or "").strip()
    if " " in text:
        date_part, time_part = text.split(" ", 1)
        return date_part, time_part[:8], f"{date_part} {time_part[:8]}"
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    date_part, time_part = now_str.split(" ", 1)
    return date_part, time_part, now_str


def _make_sort_key(recorded_at, suffix=None):
    """Build a sortable unique key like '2026-12-21 20:10:05#a1b2c3d4'."""
    tag = suffix if suffix is not None else uuid.uuid4().hex[:8]
    return f"{recorded_at}#{tag}"


def _query_all(table, **kwargs):
    """Handle DynamoDB pagination automatically so large result sets aren't truncated."""
    items = []
    response = table.query(**kwargs)
    items.extend(response.get("Items", []))
    while "LastEvaluatedKey" in response:
        response = table.query(ExclusiveStartKey=response["LastEvaluatedKey"], **kwargs)
        items.extend(response.get("Items", []))
    return items


def _scan_all(table, **kwargs):
    """Scan all items across DynamoDB pages."""
    items = []
    response = table.scan(**kwargs)
    items.extend(response.get("Items", []))
    while "LastEvaluatedKey" in response:
        response = table.scan(ExclusiveStartKey=response["LastEvaluatedKey"], **kwargs)
        items.extend(response.get("Items", []))
    return items


def get_table_definitions():
    """Return the Boto3 CreateTable specifications for all 4 ColdChain Guard tables."""
    return [
        {
            "TableName": SHIPMENTS_TABLE,
            "KeySchema": [{"AttributeName": "shipment_id", "KeyType": "HASH"}],
            "AttributeDefinitions": [
                {"AttributeName": "shipment_id", "AttributeType": "S"}
            ],
            "BillingMode": "PAY_PER_REQUEST",
        },
        {
            "TableName": READINGS_TABLE,
            "KeySchema": [
                {"AttributeName": "shipment_id", "KeyType": "HASH"},
                {"AttributeName": "reading_key", "KeyType": "RANGE"},
            ],
            "AttributeDefinitions": [
                {"AttributeName": "shipment_id", "AttributeType": "S"},
                {"AttributeName": "reading_key", "AttributeType": "S"},
            ],
            "BillingMode": "PAY_PER_REQUEST",
        },
        {
            "TableName": EXCURSIONS_TABLE,
            "KeySchema": [
                {"AttributeName": "shipment_id", "KeyType": "HASH"},
                {"AttributeName": "event_key", "KeyType": "RANGE"},
            ],
            "AttributeDefinitions": [
                {"AttributeName": "shipment_id", "AttributeType": "S"},
                {"AttributeName": "event_key", "AttributeType": "S"},
            ],
            "BillingMode": "PAY_PER_REQUEST",
        },
        {
            "TableName": AUDIT_TABLE,
            "KeySchema": [
                {"AttributeName": "audit_partition", "KeyType": "HASH"},
                {"AttributeName": "audit_key", "KeyType": "RANGE"},
            ],
            "AttributeDefinitions": [
                {"AttributeName": "audit_partition", "AttributeType": "S"},
                {"AttributeName": "audit_key", "AttributeType": "S"},
            ],
            "BillingMode": "PAY_PER_REQUEST",
        },
    ]


def check_connection(resource=None):
    """
    Verify DynamoDB connectivity and report which ColdChain Guard tables exist.
    Safe read-only operation (never creates or modifies any AWS resources).
    """
    ddb = get_dynamodb_resource(resource)
    client = ddb.meta.client
    expected = [d["TableName"] for d in get_table_definitions()]
    existing = []
    paginator = client.get_paginator("list_tables")
    for page in paginator.paginate():
        existing.extend(page.get("TableNames", []))

    present = [t for t in expected if t in existing]
    missing = [t for t in expected if t not in existing]
    return {
        "connected": True,
        "region": get_aws_region(),
        "endpoint_url": get_endpoint_url() or "AWS Cloud DynamoDB",
        "expected_tables": expected,
        "present_tables": present,
        "missing_tables": missing,
    }


def create_tables(resource=None, wait=True):
    """
    Explicitly create the 4 ColdChain Guard DynamoDB tables using PAY_PER_REQUEST
    (On-Demand) billing. Skips any table that already exists.
    """
    ddb = get_dynamodb_resource(resource)
    client = ddb.meta.client
    created = []
    skipped = []

    status = check_connection(ddb)
    existing_set = set(status["present_tables"])

    for spec in get_table_definitions():
        name = spec["TableName"]
        if name in existing_set:
            skipped.append(name)
            continue
        client.create_table(**spec)
        if wait:
            waiter = client.get_waiter("table_exists")
            waiter.wait(TableName=name)
        created.append(name)

    return {"created": created, "skipped": skipped}


def init_db():
    """
    Called by app.py at startup when STORAGE_BACKEND=dynamodb.
    Intentionally does NOT auto-create AWS tables so no cloud resources are
    ever provisioned unexpectedly.
    """
    return None


def _normalize_shipment(item):
    data = _from_decimal(item)
    data.setdefault("status", "Scheduled")
    data.setdefault("created_at", "")
    return data


def _normalize_reading(item):
    data = _from_decimal(item)
    data["id"] = data.get("reading_id", data.get("reading_key", ""))
    data["is_excursion"] = bool(data.get("is_excursion", False))
    return data


def _normalize_excursion(item):
    data = _from_decimal(item)
    dur = int(data.get("duration_seconds", 0) or 0)
    data["id"] = data.get("event_id", data.get("event_key", ""))
    data["duration_seconds"] = dur
    data["duration_label"] = format_duration(dur)
    data.setdefault("resolved_at", None)
    data.setdefault("resolved_temp", None)
    return data


def _normalize_audit(item):
    data = _from_decimal(item)
    data["id"] = data.get("seq_id", data.get("audit_key", ""))
    return {
        "id": data["id"],
        "audit_key": data.get("audit_key", ""),
        "shipment_id": data["shipment_id"],
        "event_type": data["event_type"],
        "event_date": data["event_date"],
        "event_time": data["event_time"],
        "recorded_at": data["recorded_at"],
        "description": data["description"],
    }


def _put_audit_item(ddb, shipment_id, event_type, description, recorded_at=None, audit_key=None, seq_id=None):
    """Append one permanent, immutable audit item (conditional put blocks overwrites)."""
    if recorded_at is None:
        recorded_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    event_date, event_time, full_ts = _split_timestamp(recorded_at)
    key = audit_key or _make_sort_key(full_ts)
    item = {
        "audit_partition": AUDIT_PARTITION_VALUE,
        "audit_key": key,
        "seq_id": seq_id if seq_id is not None else key,
        "shipment_id": shipment_id,
        "event_type": event_type,
        "event_date": event_date,
        "event_time": event_time,
        "recorded_at": full_ts,
        "description": description,
    }
    table = ddb.Table(AUDIT_TABLE)
    table.put_item(
        Item=item,
        ConditionExpression="attribute_not_exists(audit_key)",
    )
    return _normalize_audit(item)


def log_audit_event(shipment_id, event_type, description, recorded_at=None, resource=None):
    """Public helper to permanently append an audit event in DynamoDB."""
    ddb = get_dynamodb_resource(resource)
    return _put_audit_item(ddb, shipment_id, event_type, description, recorded_at=recorded_at)


# =========================================================
# SHIPMENT CRUD
# =========================================================
def add_shipment(
    shipment_id,
    medicine_name,
    source_location,
    destination,
    dispatch_date,
    expected_delivery_date,
    min_temp,
    max_temp,
    created_at=None,
    status="Scheduled",
    write_audit=True,
    resource=None,
):
    """
    Create a new shipment in DynamoDB using a conditional put so duplicate
    shipment_id values are rejected cleanly (raises sqlite3.IntegrityError
    to match database.py's contract with app.py).
    """
    ddb = get_dynamodb_resource(resource)
    shipments_table = ddb.Table(SHIPMENTS_TABLE)
    ts = created_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    item = {
        "shipment_id": shipment_id,
        "medicine_name": medicine_name,
        "source_location": source_location,
        "destination": destination,
        "dispatch_date": dispatch_date,
        "expected_delivery_date": expected_delivery_date,
        "min_temp": _to_decimal(round(float(min_temp), 2)),
        "max_temp": _to_decimal(round(float(max_temp), 2)),
        "status": status,
        "created_at": ts,
    }

    try:
        shipments_table.put_item(
            Item=item,
            ConditionExpression="attribute_not_exists(shipment_id)",
        )
    except ClientError as exc:
        if exc.response.get("Error", {}).get("Code") == "ConditionalCheckFailedException":
            raise sqlite3.IntegrityError(f"Shipment ID '{shipment_id}' already exists.") from exc
        raise

    if write_audit:
        _put_audit_item(
            ddb,
            shipment_id=shipment_id,
            event_type="SHIPMENT_CREATED",
            description=(
                f"Shipment created for '{medicine_name}' "
                f"({source_location} → {destination}), "
                f"dispatch {dispatch_date}, expected delivery {expected_delivery_date}, "
                f"permitted range {float(min_temp):.1f}°C – {float(max_temp):.1f}°C."
            ),
            recorded_at=ts,
        )

    return _normalize_shipment(item)


def get_all_shipments(resource=None):
    """Return all shipments sorted newest-first by created_at."""
    ddb = get_dynamodb_resource(resource)
    items = _scan_all(ddb.Table(SHIPMENTS_TABLE))
    shipments = [_normalize_shipment(item) for item in items]
    shipments.sort(key=lambda s: (s.get("created_at", ""), s.get("shipment_id", "")), reverse=True)
    return shipments


def get_shipment_by_id(shipment_id, resource=None):
    """Fetch a single shipment by primary key, or None if not found."""
    ddb = get_dynamodb_resource(resource)
    resp = ddb.Table(SHIPMENTS_TABLE).get_item(Key={"shipment_id": shipment_id})
    item = resp.get("Item")
    return _normalize_shipment(item) if item else None


def _update_shipment_status(ddb, shipment_id, new_status):
    ddb.Table(SHIPMENTS_TABLE).update_item(
        Key={"shipment_id": shipment_id},
        UpdateExpression="SET #st = :st",
        ExpressionAttributeNames={"#st": "status"},
        ExpressionAttributeValues={":st": new_status},
    )


# =========================================================
# READINGS & AUTOMATIC EXCURSION DETECTION
# =========================================================
def _get_active_excursion_item(ddb, shipment_id):
    items = _query_all(
        ddb.Table(EXCURSIONS_TABLE),
        KeyConditionExpression=Key("shipment_id").eq(shipment_id),
        ScanIndexForward=False,
    )
    for item in items:
        if item.get("status") == "Active":
            return item
    return None


def _source_description(source):
    if source == "manual":
        return "manual test"
    if source == "simulated_excursion":
        return "simulated excursion"
    return "automated sensor"


def _evaluate_excursion(ddb, shipment, temperature, recorded_at, write_audit=True):
    """Mirror of database._evaluate_excursion_in_tx for DynamoDB."""
    exc_table = ddb.Table(EXCURSIONS_TABLE)
    shipment_id = shipment["shipment_id"]
    medicine_name = shipment["medicine_name"]
    old_status = shipment.get("status", "Scheduled")
    min_temp = float(shipment["min_temp"])
    max_temp = float(shipment["max_temp"])
    temp = round(float(temperature), 1)
    exc_type = classify_temperature(temp, min_temp, max_temp)

    active = _get_active_excursion_item(ddb, shipment_id)

    # Case 1: Within permitted range
    if exc_type is None:
        if old_status != "Normal":
            _update_shipment_status(ddb, shipment_id, "Normal")
            if write_audit:
                _put_audit_item(
                    ddb,
                    shipment_id,
                    "SHIPMENT_UPDATED",
                    f"Shipment status automatically updated from '{old_status}' to 'Normal' for '{medicine_name}'.",
                    recorded_at=recorded_at,
                )
        if active is None:
            return None, "safe"

        duration = calc_duration_seconds(active["started_at"], recorded_at)
        resp = exc_table.update_item(
            Key={"shipment_id": shipment_id, "event_key": active["event_key"]},
            UpdateExpression=(
                "SET #st = :st, resolved_at = :ra, resolved_temp = :rt, "
                "last_reading_at = :lr, duration_seconds = :dur"
            ),
            ExpressionAttributeNames={"#st": "status"},
            ExpressionAttributeValues={
                ":st": "Resolved",
                ":ra": recorded_at,
                ":rt": _to_decimal(temp),
                ":lr": recorded_at,
                ":dur": duration,
            },
            ReturnValues="ALL_NEW",
        )
        resolved = _normalize_excursion(resp["Attributes"])
        if write_audit:
            _put_audit_item(
                ddb,
                shipment_id,
                "EXCURSION_RESOLVED",
                (
                    f"Temperature returned to normal ({temp:.1f}°C within "
                    f"{min_temp:.1f}°C – {max_temp:.1f}°C). "
                    f"{active['excursion_type']}-temperature excursion resolved after "
                    f"{format_duration(duration)} (peak {float(active['peak_temp']):.1f}°C)."
                ),
                recorded_at=recorded_at,
            )
        return resolved, "resolved"

    # Case 2: Out of range (High or Low)
    if old_status != "Excursion":
        _update_shipment_status(ddb, shipment_id, "Excursion")
        if write_audit:
            _put_audit_item(
                ddb,
                shipment_id,
                "SHIPMENT_UPDATED",
                f"Shipment status automatically updated from '{old_status}' to 'Excursion' for '{medicine_name}'.",
                recorded_at=recorded_at,
            )

    if active is not None and active["excursion_type"] == exc_type:
        new_peak = (
            max(float(active["peak_temp"]), temp)
            if exc_type == "High"
            else min(float(active["peak_temp"]), temp)
        )
        duration = calc_duration_seconds(active["started_at"], recorded_at)
        new_count = int(active.get("reading_count", 1)) + 1
        resp = exc_table.update_item(
            Key={"shipment_id": shipment_id, "event_key": active["event_key"]},
            UpdateExpression=(
                "SET peak_temp = :pk, latest_temp = :lt, last_reading_at = :lr, "
                "duration_seconds = :dur, reading_count = :rc"
            ),
            ExpressionAttributeValues={
                ":pk": _to_decimal(new_peak),
                ":lt": _to_decimal(temp),
                ":lr": recorded_at,
                ":dur": duration,
                ":rc": new_count,
            },
            ReturnValues="ALL_NEW",
        )
        return _normalize_excursion(resp["Attributes"]), "ongoing"

    # Close previous opposite-direction excursion if needed
    if active is not None and active["excursion_type"] != exc_type:
        old_dur = calc_duration_seconds(active["started_at"], recorded_at)
        exc_table.update_item(
            Key={"shipment_id": shipment_id, "event_key": active["event_key"]},
            UpdateExpression=(
                "SET #st = :st, resolved_at = :ra, resolved_temp = :rt, "
                "last_reading_at = :lr, duration_seconds = :dur"
            ),
            ExpressionAttributeNames={"#st": "status"},
            ExpressionAttributeValues={
                ":st": "Resolved",
                ":ra": recorded_at,
                ":rt": _to_decimal(temp),
                ":lr": recorded_at,
                ":dur": old_dur,
            },
        )
        if write_audit:
            _put_audit_item(
                ddb,
                shipment_id,
                "EXCURSION_RESOLVED",
                (
                    f"Previous {active['excursion_type']}-temperature excursion closed after "
                    f"{format_duration(old_dur)} due to direction change at {temp:.1f}°C."
                ),
                recorded_at=recorded_at,
            )

    event_key = _make_sort_key(recorded_at)
    new_event = {
        "shipment_id": shipment_id,
        "event_key": event_key,
        "event_id": event_key,
        "medicine_name": medicine_name,
        "excursion_type": exc_type,
        "status": "Active",
        "start_temp": _to_decimal(temp),
        "peak_temp": _to_decimal(temp),
        "latest_temp": _to_decimal(temp),
        "permitted_min": _to_decimal(min_temp),
        "permitted_max": _to_decimal(max_temp),
        "started_at": recorded_at,
        "last_reading_at": recorded_at,
        "resolved_at": None,
        "resolved_temp": None,
        "duration_seconds": 0,
        "reading_count": 1,
    }
    exc_table.put_item(
        Item=new_event,
        ConditionExpression="attribute_not_exists(event_key)",
    )
    if write_audit:
        audit_type = "EXCURSION_HIGH" if exc_type == "High" else "EXCURSION_LOW"
        direction_word = "above maximum" if exc_type == "High" else "below minimum"
        _put_audit_item(
            ddb,
            shipment_id,
            audit_type,
            (
                f"{exc_type}-temperature excursion detected for '{medicine_name}': "
                f"{temp:.1f}°C is {direction_word} (permitted {min_temp:.1f}°C – {max_temp:.1f}°C)."
            ),
            recorded_at=recorded_at,
        )
    return _normalize_excursion(new_event), "started"


def add_sensor_reading(shipment_id, temperature, humidity, is_excursion=False, source="auto", resource=None):
    """
    Save a sensor reading in DynamoDB, write the monitoring audit event, and
    automatically evaluate/update/resolve excursions.
    """
    ddb = get_dynamodb_resource(resource)
    shipment = get_shipment_by_id(shipment_id, resource=ddb)
    if shipment is None:
        raise ValueError(f"Shipment '{shipment_id}' not found.")

    recorded_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    temp_val = round(float(temperature), 1)
    hum_val = round(float(humidity), 1)
    exc_type = classify_temperature(temp_val, shipment["min_temp"], shipment["max_temp"])
    excursion_flag = exc_type is not None
    reading_key = _make_sort_key(recorded_at)

    reading_item = {
        "shipment_id": shipment_id,
        "reading_key": reading_key,
        "reading_id": reading_key,
        "temperature": _to_decimal(temp_val),
        "humidity": _to_decimal(hum_val),
        "is_excursion": excursion_flag,
        "source": source,
        "recorded_at": recorded_at,
    }
    ddb.Table(READINGS_TABLE).put_item(
        Item=reading_item,
        ConditionExpression="attribute_not_exists(reading_key)",
    )

    status_note = f"{exc_type} excursion" if exc_type else "Safe"
    _put_audit_item(
        ddb,
        shipment_id,
        "MONITORING_READING",
        (
            f"Recorded {_source_description(source)} reading: "
            f"{temp_val:.1f}°C, {hum_val:.1f}% RH ({status_note}; "
            f"permitted {float(shipment['min_temp']):.1f}°C – {float(shipment['max_temp']):.1f}°C)."
        ),
        recorded_at=recorded_at,
    )

    excursion_event, transition = _evaluate_excursion(
        ddb, shipment, temp_val, recorded_at, write_audit=True
    )

    return {
        "id": reading_key,
        "shipment_id": shipment_id,
        "temperature": temp_val,
        "humidity": hum_val,
        "is_excursion": excursion_flag,
        "excursion_type": exc_type,
        "excursion_transition": transition,
        "excursion_event": excursion_event,
        "source": source,
        "recorded_at": recorded_at,
    }


def get_readings_for_shipment(shipment_id, limit=30, resource=None):
    """Return the most recent readings chronologically (oldest -> newest)."""
    ddb = get_dynamodb_resource(resource)
    resp = ddb.Table(READINGS_TABLE).query(
        KeyConditionExpression=Key("shipment_id").eq(shipment_id),
        ScanIndexForward=False,
        Limit=int(limit),
    )
    items = list(reversed(resp.get("Items", [])))
    return [_normalize_reading(item) for item in items]


def get_excursion_events(status_filter=None, resource=None):
    """Return all excursion events across all shipments (Active first, newest first)."""
    ddb = get_dynamodb_resource(resource)
    items = _scan_all(ddb.Table(EXCURSIONS_TABLE))
    shipments_map = {s["shipment_id"]: s["medicine_name"] for s in get_all_shipments(resource=ddb)}

    events = []
    for item in items:
        ev = _normalize_excursion(item)
        if not ev.get("medicine_name"):
            ev["medicine_name"] = shipments_map.get(ev["shipment_id"], "")
        if status_filter in ("Active", "Resolved") and ev["status"] != status_filter:
            continue
        events.append(ev)

    events.sort(
        key=lambda e: (0 if e["status"] == "Active" else 1, e.get("started_at", ""), str(e.get("id", ""))),
    )
    # Show newest within Active / Resolved groups
    active_e = sorted(
        [e for e in events if e["status"] == "Active"],
        key=lambda e: (e.get("started_at", ""), str(e.get("event_key", ""))),
        reverse=True,
    )
    resolved_e = sorted(
        [e for e in events if e["status"] == "Resolved"],
        key=lambda e: (e.get("started_at", ""), str(e.get("event_key", ""))),
        reverse=True,
    )
    if status_filter == "Active":
        return active_e
    if status_filter == "Resolved":
        return resolved_e
    return active_e + resolved_e


def get_active_excursion_for_shipment(shipment_id, resource=None):
    ddb = get_dynamodb_resource(resource)
    item = _get_active_excursion_item(ddb, shipment_id)
    if not item:
        return None
    ev = _normalize_excursion(item)
    if not ev.get("medicine_name"):
        s = get_shipment_by_id(shipment_id, resource=ddb)
        ev["medicine_name"] = s["medicine_name"] if s else ""
    return ev


def get_shipment_monitoring_overview(resource=None):
    ddb = get_dynamodb_resource(resource)
    shipments = get_all_shipments(resource=ddb)
    result = []
    for s in shipments:
        sid = s["shipment_id"]
        recent = get_readings_for_shipment(sid, limit=1, resource=ddb)
        latest = recent[-1] if recent else None
        active = get_active_excursion_for_shipment(sid, resource=ddb)

        if active is not None:
            live_status = "Excursion"
        elif latest is not None:
            live_status = "Normal"
        else:
            live_status = "No Readings"

        result.append(
            {
                "shipment_id": sid,
                "medicine_name": s["medicine_name"],
                "min_temp": s["min_temp"],
                "max_temp": s["max_temp"],
                "latest_temp": latest["temperature"] if latest else None,
                "latest_humidity": latest["humidity"] if latest else None,
                "last_recorded_at": latest["recorded_at"] if latest else None,
                "live_status": live_status,
                "active_excursion": active,
            }
        )
    return result


# =========================================================
# AUDIT TRAIL QUERIES (READ-ONLY)
# =========================================================
def get_audit_logs(shipment_id="", event_type="", search="", order="asc", resource=None):
    ddb = get_dynamodb_resource(resource)
    scan_forward = str(order).lower() != "desc"
    items = _query_all(
        ddb.Table(AUDIT_TABLE),
        KeyConditionExpression=Key("audit_partition").eq(AUDIT_PARTITION_VALUE),
        ScanIndexForward=scan_forward,
    )
    needle = search.lower() if search else ""
    logs = []
    for item in items:
        log = _normalize_audit(item)
        if shipment_id and log["shipment_id"] != shipment_id:
            continue
        if event_type and log["event_type"] != event_type:
            continue
        if needle:
            haystack = f"{log['shipment_id']} {log['event_type']} {log['description']}".lower()
            if needle not in haystack:
                continue
        logs.append(log)
    return logs


def get_audit_shipment_ids(resource=None):
    logs = get_audit_logs(resource=resource)
    return sorted({log["shipment_id"] for log in logs})


def get_audit_summary(resource=None):
    logs = get_audit_logs(resource=resource)
    return {
        "total": len(logs),
        "shipments": sum(1 for l in logs if l["event_type"] in ("SHIPMENT_CREATED", "SHIPMENT_UPDATED")),
        "readings": sum(1 for l in logs if l["event_type"] == "MONITORING_READING"),
        "excursions": sum(
            1 for l in logs if l["event_type"] in ("EXCURSION_HIGH", "EXCURSION_LOW", "EXCURSION_RESOLVED")
        ),
    }


# =========================================================
# COMPLIANCE REPORT AGGREGATION
# =========================================================
def build_compliance_report_data(shipment_id, start_date="", end_date="", resource=None):
    ddb = get_dynamodb_resource(resource)
    shipment = get_shipment_by_id(shipment_id, resource=ddb)
    if shipment is None:
        return None

    # Readings filtered by date range
    all_readings = _query_all(
        ddb.Table(READINGS_TABLE),
        KeyConditionExpression=Key("shipment_id").eq(shipment_id),
        ScanIndexForward=True,
    )
    filtered_readings = []
    for r in all_readings:
        nr = _normalize_reading(r)
        r_date = nr["recorded_at"][:10]
        if start_date and r_date < start_date:
            continue
        if end_date and r_date > end_date:
            continue
        filtered_readings.append(nr)

    total_readings = len(filtered_readings)
    if total_readings > 0:
        temps = [float(r["temperature"]) for r in filtered_readings]
        hums = [float(r["humidity"]) for r in filtered_readings]
        safe_count = sum(1 for r in filtered_readings if not r["is_excursion"])
        exc_count = total_readings - safe_count
        monitoring_summary = {
            "total_readings": total_readings,
            "safe_readings": safe_count,
            "excursion_readings": exc_count,
            "min_temp": round(min(temps), 1),
            "avg_temp": round(sum(temps) / total_readings, 1),
            "max_temp": round(max(temps), 1),
            "min_humidity": round(min(hums), 1),
            "avg_humidity": round(sum(hums) / total_readings, 1),
            "max_humidity": round(max(hums), 1),
            "first_reading_at": filtered_readings[0]["recorded_at"],
            "last_reading_at": filtered_readings[-1]["recorded_at"],
        }
    else:
        monitoring_summary = {
            "total_readings": 0,
            "safe_readings": 0,
            "excursion_readings": 0,
            "min_temp": None,
            "avg_temp": None,
            "max_temp": None,
            "min_humidity": None,
            "avg_humidity": None,
            "max_humidity": None,
            "first_reading_at": None,
            "last_reading_at": None,
        }

    # Excursions filtered by start date
    all_exc = _query_all(
        ddb.Table(EXCURSIONS_TABLE),
        KeyConditionExpression=Key("shipment_id").eq(shipment_id),
        ScanIndexForward=True,
    )
    excursions = []
    for e in all_exc:
        ne = _normalize_excursion(e)
        e_date = ne["started_at"][:10]
        if start_date and e_date < start_date:
            continue
        if end_date and e_date > end_date:
            continue
        excursions.append(ne)

    active_excursions = [e for e in excursions if e["status"] == "Active"]
    resolved_excursions = [e for e in excursions if e["status"] == "Resolved"]
    total_exc_seconds = sum(int(e["duration_seconds"] or 0) for e in excursions)

    # Audit records filtered by date range
    all_audit = get_audit_logs(shipment_id=shipment_id, order="asc", resource=ddb)
    audit_records = [
        l for l in all_audit
        if (not start_date or l["event_date"] >= start_date)
        and (not end_date or l["event_date"] <= end_date)
    ]

    if active_excursions:
        compliance = {
            "label": "Non-Compliant",
            "badge_class": "status-excursion",
            "banner_class": "compliance-noncompliant",
            "reason": (
                f"{len(active_excursions)} active temperature excursion(s) remain unresolved "
                "for this shipment. Immediate corrective action is required."
            ),
        }
    elif resolved_excursions:
        compliance = {
            "label": "Compliant with Deviations",
            "badge_class": "status-warning",
            "banner_class": "compliance-deviation",
            "reason": (
                f"{len(resolved_excursions)} temperature excursion(s) occurred during this period, "
                "but all returned within the permitted range and were recorded in the audit trail."
            ),
        }
    elif total_readings > 0:
        compliance = {
            "label": "Compliant",
            "badge_class": "status-normal",
            "banner_class": "compliance-compliant",
            "reason": (
                f"All {total_readings} recorded temperature readings remained within the "
                f"permitted range ({float(shipment['min_temp']):.1f}°C – {float(shipment['max_temp']):.1f}°C) "
                "with zero excursions."
            ),
        }
    else:
        compliance = {
            "label": "Pending Data",
            "badge_class": "status-neutral",
            "banner_class": "compliance-pending",
            "reason": (
                "No monitoring readings or excursion events were found in the selected date range."
            ),
        }

    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "start_date": start_date,
        "end_date": end_date,
        "date_range_label": (
            f"{start_date or 'Beginning'} to {end_date or 'Latest'}"
            if (start_date or end_date)
            else "All Recorded Dates"
        ),
        "shipment": shipment,
        "monitoring": monitoring_summary,
        "excursions": excursions,
        "excursion_summary": {
            "total": len(excursions),
            "active": len(active_excursions),
            "resolved": len(resolved_excursions),
            "total_duration_seconds": total_exc_seconds,
            "total_duration_label": format_duration(total_exc_seconds),
        },
        "audit_records": audit_records,
        "event_labels": dict(AUDIT_EVENT_TYPES),
        "compliance": compliance,
    }
