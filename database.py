"""
Cold-Chain Excursion Detection and Regulatory Audit-Trail System
Local SQLite Database Helper (Module 2: Shipment Management)

Python includes SQLite built in (via the 'sqlite3' module), so you
don't need to install any separate database software. All shipments
are saved in a single local file named 'coldchain.db'.
"""

import os
import sqlite3
from datetime import datetime

# Always place coldchain.db inside the same folder as this file
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "coldchain.db")


def get_connection():
    """Open a connection to the SQLite database."""
    conn = sqlite3.connect(DB_PATH)
    # Row lets us access columns by name (e.g., row["medicine_name"])
    conn.row_factory = sqlite3.Row
    # Enforce foreign key relationships between tables
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    """Create database tables if they do not already exist."""
    conn = get_connection()
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS shipments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                shipment_id TEXT UNIQUE NOT NULL,
                medicine_name TEXT NOT NULL,
                source_location TEXT NOT NULL,
                destination TEXT NOT NULL,
                dispatch_date TEXT NOT NULL,
                expected_delivery_date TEXT NOT NULL,
                min_temp REAL NOT NULL,
                max_temp REAL NOT NULL,
                status TEXT NOT NULL DEFAULT 'Scheduled',
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        # Module 3: Store temperature & humidity readings linked to a shipment
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sensor_readings (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                shipment_id TEXT NOT NULL,
                temperature REAL NOT NULL,
                humidity REAL NOT NULL,
                is_excursion INTEGER NOT NULL DEFAULT 0,
                source TEXT NOT NULL DEFAULT 'auto',
                recorded_at TEXT NOT NULL,
                FOREIGN KEY (shipment_id) REFERENCES shipments (shipment_id)
                    ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_readings_shipment_id
            ON sensor_readings (shipment_id, id DESC)
            """
        )
        # Module 4: Store automatic temperature excursion events (active & resolved)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS excursion_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                shipment_id TEXT NOT NULL,
                excursion_type TEXT NOT NULL,
                status TEXT NOT NULL,
                start_temp REAL NOT NULL,
                peak_temp REAL NOT NULL,
                latest_temp REAL NOT NULL,
                permitted_min REAL NOT NULL,
                permitted_max REAL NOT NULL,
                started_at TEXT NOT NULL,
                last_reading_at TEXT NOT NULL,
                resolved_at TEXT,
                resolved_temp REAL,
                duration_seconds INTEGER NOT NULL DEFAULT 0,
                reading_count INTEGER NOT NULL DEFAULT 1,
                FOREIGN KEY (shipment_id) REFERENCES shipments (shipment_id)
                    ON DELETE CASCADE
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_excursions_status
            ON excursion_events (status, id DESC)
            """
        )
        # Module 5: Permanent, append-only regulatory audit trail table.
        # Intentionally has NO ON DELETE CASCADE so audit history survives permanently.
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                shipment_id TEXT NOT NULL,
                event_type TEXT NOT NULL,
                event_date TEXT NOT NULL,
                event_time TEXT NOT NULL,
                recorded_at TEXT NOT NULL,
                description TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_audit_shipment_type
            ON audit_logs (shipment_id, event_type, id)
            """
        )
        # Protect audit records at the database level so they cannot be edited or deleted
        conn.execute(
            """
            CREATE TRIGGER IF NOT EXISTS prevent_audit_update
            BEFORE UPDATE ON audit_logs
            BEGIN
                SELECT RAISE(ABORT, 'Audit trail records are immutable and cannot be modified.');
            END
            """
        )
        conn.execute(
            """
            CREATE TRIGGER IF NOT EXISTS prevent_audit_delete
            BEFORE DELETE ON audit_logs
            BEGIN
                SELECT RAISE(ABORT, 'Audit trail records are immutable and cannot be deleted.');
            END
            """
        )
        conn.commit()
    finally:
        conn.close()

    # One-time backfill for any sensor_readings recorded before Module 4 existed
    sync_excursions_from_history()
    # One-time backfill for existing shipments & excursion events into the audit trail
    backfill_audit_trail()


def add_shipment(
    shipment_id,
    medicine_name,
    source_location,
    destination,
    dispatch_date,
    expected_delivery_date,
    min_temp,
    max_temp,
):
    """
    Insert a new shipment into the database.
    Uses '?' placeholders to keep SQL queries safe from injection.
    Raises sqlite3.IntegrityError if shipment_id already exists.
    """
    conn = get_connection()
    try:
        conn.execute(
            """
            INSERT INTO shipments (
                shipment_id,
                medicine_name,
                source_location,
                destination,
                dispatch_date,
                expected_delivery_date,
                min_temp,
                max_temp
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                shipment_id,
                medicine_name,
                source_location,
                destination,
                dispatch_date,
                expected_delivery_date,
                min_temp,
                max_temp,
            ),
        )
        # Automatically record shipment creation in the permanent audit trail
        _insert_audit_log_in_tx(
            conn=conn,
            shipment_id=shipment_id,
            event_type="SHIPMENT_CREATED",
            description=(
                f"Shipment created for '{medicine_name}' "
                f"({source_location} → {destination}), "
                f"dispatch {dispatch_date}, expected delivery {expected_delivery_date}, "
                f"permitted range {float(min_temp):.1f}°C – {float(max_temp):.1f}°C."
            ),
        )
        conn.commit()
    finally:
        conn.close()


def get_all_shipments():
    """Return all saved shipments, newest first."""
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT
                id,
                shipment_id,
                medicine_name,
                source_location,
                destination,
                dispatch_date,
                expected_delivery_date,
                min_temp,
                max_temp,
                status,
                created_at
            FROM shipments
            ORDER BY id DESC
            """
        ).fetchall()
        return rows
    finally:
        conn.close()


def get_shipment_by_id(shipment_id):
    """Fetch a single shipment by its unique shipment_id, or None if not found."""
    conn = get_connection()
    try:
        row = conn.execute(
            """
            SELECT
                id,
                shipment_id,
                medicine_name,
                source_location,
                destination,
                dispatch_date,
                expected_delivery_date,
                min_temp,
                max_temp,
                status,
                created_at
            FROM shipments
            WHERE shipment_id = ?
            """,
            (shipment_id,),
        ).fetchone()
        return row
    finally:
        conn.close()


def calc_duration_seconds(start_str, end_str):
    """Calculate whole seconds between two 'YYYY-MM-DD HH:MM:SS' timestamps."""
    try:
        start_dt = datetime.strptime(start_str, "%Y-%m-%d %H:%M:%S")
        end_dt = datetime.strptime(end_str, "%Y-%m-%d %H:%M:%S")
        return max(0, int((end_dt - start_dt).total_seconds()))
    except (TypeError, ValueError):
        return 0


def format_duration(seconds):
    """Format a duration in seconds as a readable string like '2m 15s'."""
    total = max(0, int(seconds or 0))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}h {minutes}m {secs}s"
    if minutes > 0:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def classify_temperature(temperature, min_temp, max_temp):
    """
    Compare a temperature reading against permitted limits.
    Returns:
      'High' if temperature > max_temp
      'Low'  if temperature < min_temp
      None   if within [min_temp, max_temp]
    """
    temp = float(temperature)
    if temp > float(max_temp):
        return "High"
    if temp < float(min_temp):
        return "Low"
    return None


def _row_to_excursion_dict(row):
    """Convert a SQLite excursion row (with optional medicine_name) to a dict."""
    keys = row.keys()
    return {
        "id": row["id"],
        "shipment_id": row["shipment_id"],
        "medicine_name": row["medicine_name"] if "medicine_name" in keys else "",
        "excursion_type": row["excursion_type"],
        "status": row["status"],
        "start_temp": row["start_temp"],
        "peak_temp": row["peak_temp"],
        "latest_temp": row["latest_temp"],
        "permitted_min": row["permitted_min"],
        "permitted_max": row["permitted_max"],
        "started_at": row["started_at"],
        "last_reading_at": row["last_reading_at"],
        "resolved_at": row["resolved_at"],
        "resolved_temp": row["resolved_temp"],
        "duration_seconds": row["duration_seconds"],
        "duration_label": format_duration(row["duration_seconds"]),
        "reading_count": row["reading_count"],
    }


def _split_timestamp(ts_str):
    """Split 'YYYY-MM-DD HH:MM:SS' into (date_str, time_str, full_str)."""
    text = str(ts_str or "").strip()
    if " " in text:
        date_part, time_part = text.split(" ", 1)
        return date_part, time_part[:8], f"{date_part} {time_part[:8]}"
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    date_part, time_part = now_str.split(" ", 1)
    return date_part, time_part, now_str


def _insert_audit_log_in_tx(conn, shipment_id, event_type, description, recorded_at=None):
    """Append one permanent, read-only audit record inside an open DB transaction."""
    if recorded_at is None:
        recorded_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    event_date, event_time, full_ts = _split_timestamp(recorded_at)
    conn.execute(
        """
        INSERT INTO audit_logs (
            shipment_id,
            event_type,
            event_date,
            event_time,
            recorded_at,
            description
        )
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (shipment_id, event_type, event_date, event_time, full_ts, description),
    )


def log_audit_event(shipment_id, event_type, description, recorded_at=None):
    """Public helper to permanently append an audit event from any module."""
    conn = get_connection()
    try:
        _insert_audit_log_in_tx(conn, shipment_id, event_type, description, recorded_at=recorded_at)
        conn.commit()
    finally:
        conn.close()


def _evaluate_excursion_in_tx(conn, shipment, temperature, recorded_at, write_audit=True):
    """
    Run excursion detection inside an existing DB transaction.
    Detects:
      - Start of a High or Low excursion
      - Ongoing excursion (updates peak temp, latest temp, count, duration)
      - Resolution when temperature returns to [min_temp, max_temp]
      - Direction flip (e.g., High directly to Low)
    Returns (event_dict_or_none, transition_name).
    """
    shipment_id = shipment["shipment_id"]
    medicine_name = shipment["medicine_name"]
    old_status = shipment["status"]
    min_temp = float(shipment["min_temp"])
    max_temp = float(shipment["max_temp"])
    temp = round(float(temperature), 1)
    exc_type = classify_temperature(temp, min_temp, max_temp)

    active = conn.execute(
        """
        SELECT *
        FROM excursion_events
        WHERE shipment_id = ? AND status = 'Active'
        ORDER BY id DESC
        LIMIT 1
        """,
        (shipment_id,),
    ).fetchone()

    # Case 1: Temperature is safely within permitted limits
    if exc_type is None:
        conn.execute(
            "UPDATE shipments SET status = 'Normal' WHERE shipment_id = ?",
            (shipment_id,),
        )
        if write_audit and old_status != "Normal":
            _insert_audit_log_in_tx(
                conn,
                shipment_id,
                "SHIPMENT_UPDATED",
                f"Shipment status automatically updated from '{old_status}' to 'Normal' for '{medicine_name}'.",
                recorded_at=recorded_at,
            )
        if active is None:
            return None, "safe"

        # Active excursion just returned to safe range -> resolve it!
        duration = calc_duration_seconds(active["started_at"], recorded_at)
        conn.execute(
            """
            UPDATE excursion_events
            SET status = 'Resolved',
                resolved_at = ?,
                resolved_temp = ?,
                last_reading_at = ?,
                duration_seconds = ?
            WHERE id = ?
            """,
            (recorded_at, temp, recorded_at, duration, active["id"]),
        )
        resolved = conn.execute(
            """
            SELECT e.*, s.medicine_name
            FROM excursion_events e
            JOIN shipments s ON s.shipment_id = e.shipment_id
            WHERE e.id = ?
            """,
            (active["id"],),
        ).fetchone()
        if write_audit:
            _insert_audit_log_in_tx(
                conn,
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
        return _row_to_excursion_dict(resolved), "resolved"

    # Case 2: Temperature is outside range (High or Low)
    conn.execute(
        "UPDATE shipments SET status = 'Excursion' WHERE shipment_id = ?",
        (shipment_id,),
    )
    if write_audit and old_status != "Excursion":
        _insert_audit_log_in_tx(
            conn,
            shipment_id,
            "SHIPMENT_UPDATED",
            f"Shipment status automatically updated from '{old_status}' to 'Excursion' for '{medicine_name}'.",
            recorded_at=recorded_at,
        )

    if active is not None and active["excursion_type"] == exc_type:
        # Continuing the same active excursion event
        new_peak = (
            max(float(active["peak_temp"]), temp)
            if exc_type == "High"
            else min(float(active["peak_temp"]), temp)
        )
        duration = calc_duration_seconds(active["started_at"], recorded_at)
        conn.execute(
            """
            UPDATE excursion_events
            SET peak_temp = ?,
                latest_temp = ?,
                last_reading_at = ?,
                duration_seconds = ?,
                reading_count = reading_count + 1
            WHERE id = ?
            """,
            (new_peak, temp, recorded_at, duration, active["id"]),
        )
        updated = conn.execute(
            """
            SELECT e.*, s.medicine_name
            FROM excursion_events e
            JOIN shipments s ON s.shipment_id = e.shipment_id
            WHERE e.id = ?
            """,
            (active["id"],),
        ).fetchone()
        return _row_to_excursion_dict(updated), "ongoing"

    # If direction flipped directly from High -> Low (or Low -> High), close the old event
    if active is not None and active["excursion_type"] != exc_type:
        old_duration = calc_duration_seconds(active["started_at"], recorded_at)
        conn.execute(
            """
            UPDATE excursion_events
            SET status = 'Resolved',
                resolved_at = ?,
                resolved_temp = ?,
                last_reading_at = ?,
                duration_seconds = ?
            WHERE id = ?
            """,
            (recorded_at, temp, recorded_at, old_duration, active["id"]),
        )
        if write_audit:
            _insert_audit_log_in_tx(
                conn,
                shipment_id,
                "EXCURSION_RESOLVED",
                (
                    f"Previous {active['excursion_type']}-temperature excursion closed after "
                    f"{format_duration(old_duration)} due to direction change at {temp:.1f}°C."
                ),
                recorded_at=recorded_at,
            )

    # Start a brand new Active excursion event
    cursor = conn.execute(
        """
        INSERT INTO excursion_events (
            shipment_id,
            excursion_type,
            status,
            start_temp,
            peak_temp,
            latest_temp,
            permitted_min,
            permitted_max,
            started_at,
            last_reading_at,
            duration_seconds,
            reading_count
        )
        VALUES (?, ?, 'Active', ?, ?, ?, ?, ?, ?, ?, 0, 1)
        """,
        (
            shipment_id,
            exc_type,
            temp,
            temp,
            temp,
            min_temp,
            max_temp,
            recorded_at,
            recorded_at,
        ),
    )
    created = conn.execute(
        """
        SELECT e.*, s.medicine_name
        FROM excursion_events e
        JOIN shipments s ON s.shipment_id = e.shipment_id
        WHERE e.id = ?
        """,
        (cursor.lastrowid,),
    ).fetchone()
    if write_audit:
        audit_type = "EXCURSION_HIGH" if exc_type == "High" else "EXCURSION_LOW"
        direction_word = "above maximum" if exc_type == "High" else "below minimum"
        _insert_audit_log_in_tx(
            conn,
            shipment_id,
            audit_type,
            (
                f"{exc_type}-temperature excursion detected for '{medicine_name}': "
                f"{temp:.1f}°C is {direction_word} (permitted {min_temp:.1f}°C – {max_temp:.1f}°C)."
            ),
            recorded_at=recorded_at,
        )
    return _row_to_excursion_dict(created), "started"


def sync_excursions_from_history():
    """
    One-time backfill: if excursion_events is empty but sensor_readings already
    contains readings from Module 3, replay them chronologically to populate
    excursion events and shipment statuses accurately.
    """
    conn = get_connection()
    try:
        event_count = conn.execute("SELECT COUNT(*) FROM excursion_events").fetchone()[0]
        if event_count > 0:
            return

        shipments = conn.execute("SELECT * FROM shipments").fetchall()
        for shipment in shipments:
            rows = conn.execute(
                """
                SELECT temperature, recorded_at
                FROM sensor_readings
                WHERE shipment_id = ?
                ORDER BY id ASC
                """,
                (shipment["shipment_id"],),
            ).fetchall()
            for r in rows:
                _evaluate_excursion_in_tx(
                    conn, shipment, r["temperature"], r["recorded_at"], write_audit=False
                )
        conn.commit()
    finally:
        conn.close()


def backfill_audit_trail():
    """
    One-time backfill: when audit_logs is empty, record existing shipments
    and existing excursion events in chronological order.
    """
    conn = get_connection()
    try:
        count = conn.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0]
        if count > 0:
            return

        entries = []

        # 1. Existing shipments -> SHIPMENT_CREATED
        shipments = conn.execute("SELECT * FROM shipments").fetchall()
        for s in shipments:
            _, _, full_ts = _split_timestamp(s["created_at"])
            entries.append(
                (
                    full_ts,
                    0,
                    s["shipment_id"],
                    "SHIPMENT_CREATED",
                    (
                        f"[Backfilled] Shipment created for '{s['medicine_name']}' "
                        f"({s['source_location']} → {s['destination']}), "
                        f"dispatch {s['dispatch_date']}, expected delivery {s['expected_delivery_date']}, "
                        f"permitted range {float(s['min_temp']):.1f}°C – {float(s['max_temp']):.1f}°C."
                    ),
                )
            )

        # 2. Existing excursion events -> EXCURSION_HIGH / LOW (+ RESOLVED if closed)
        excursions = conn.execute(
            """
            SELECT e.*, s.medicine_name
            FROM excursion_events e
            JOIN shipments s ON s.shipment_id = e.shipment_id
            """
        ).fetchall()
        for e in excursions:
            audit_type = "EXCURSION_HIGH" if e["excursion_type"] == "High" else "EXCURSION_LOW"
            direction_word = "above maximum" if e["excursion_type"] == "High" else "below minimum"
            _, _, start_ts = _split_timestamp(e["started_at"])
            entries.append(
                (
                    start_ts,
                    1,
                    e["shipment_id"],
                    audit_type,
                    (
                        f"[Backfilled] {e['excursion_type']}-temperature excursion detected for "
                        f"'{e['medicine_name']}': {float(e['start_temp']):.1f}°C is {direction_word} "
                        f"(permitted {float(e['permitted_min']):.1f}°C – {float(e['permitted_max']):.1f}°C)."
                    ),
                )
            )
            if e["status"] == "Resolved" and e["resolved_at"]:
                _, _, res_ts = _split_timestamp(e["resolved_at"])
                entries.append(
                    (
                        res_ts,
                        2,
                        e["shipment_id"],
                        "EXCURSION_RESOLVED",
                        (
                            f"[Backfilled] Temperature returned to normal "
                            f"({float(e['resolved_temp']):.1f}°C within "
                            f"{float(e['permitted_min']):.1f}°C – {float(e['permitted_max']):.1f}°C). "
                            f"{e['excursion_type']}-temperature excursion resolved after "
                            f"{format_duration(e['duration_seconds'])} "
                            f"(peak {float(e['peak_temp']):.1f}°C)."
                        ),
                    )
                )

        # Insert in true chronological order
        entries.sort(key=lambda item: (item[0], item[1]))
        for full_ts, _, shipment_id, event_type, description in entries:
            _insert_audit_log_in_tx(conn, shipment_id, event_type, description, recorded_at=full_ts)

        conn.commit()
    finally:
        conn.close()


def _source_description(source):
    if source == "manual":
        return "manual test"
    if source == "simulated_excursion":
        return "simulated excursion"
    return "automated sensor"


def add_sensor_reading(shipment_id, temperature, humidity, is_excursion, source="auto"):
    """
    Save one temperature & humidity reading for a shipment into SQLite,
    record the monitoring event in the audit trail, and automatically
    detect/update/resolve excursion events in the same transaction.
    Returns the saved reading dictionary (with excursion_type and excursion_event).
    """
    recorded_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    temp_val = round(float(temperature), 1)
    hum_val = round(float(humidity), 1)

    conn = get_connection()
    try:
        shipment = conn.execute(
            "SELECT * FROM shipments WHERE shipment_id = ?",
            (shipment_id,),
        ).fetchone()
        if shipment is None:
            raise ValueError(f"Shipment '{shipment_id}' not found.")

        # Always compute excursion status directly from the shipment's own limits
        exc_type = classify_temperature(temp_val, shipment["min_temp"], shipment["max_temp"])
        excursion_flag = 1 if exc_type is not None else 0

        cursor = conn.execute(
            """
            INSERT INTO sensor_readings (
                shipment_id,
                temperature,
                humidity,
                is_excursion,
                source,
                recorded_at
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (shipment_id, temp_val, hum_val, excursion_flag, source, recorded_at),
        )
        # Log monitoring event in the permanent audit trail
        status_note = f"{exc_type} excursion" if exc_type else "Safe"
        _insert_audit_log_in_tx(
            conn,
            shipment_id,
            "MONITORING_READING",
            (
                f"Recorded {_source_description(source)} reading: "
                f"{temp_val:.1f}°C, {hum_val:.1f}% RH ({status_note}; "
                f"permitted {float(shipment['min_temp']):.1f}°C – {float(shipment['max_temp']):.1f}°C)."
            ),
            recorded_at=recorded_at,
        )
        excursion_event, transition = _evaluate_excursion_in_tx(
            conn, shipment, temp_val, recorded_at, write_audit=True
        )
        conn.commit()

        return {
            "id": cursor.lastrowid,
            "shipment_id": shipment_id,
            "temperature": temp_val,
            "humidity": hum_val,
            "is_excursion": bool(excursion_flag),
            "excursion_type": exc_type,
            "excursion_transition": transition,
            "excursion_event": excursion_event,
            "source": source,
            "recorded_at": recorded_at,
        }
    finally:
        conn.close()


def get_excursion_events(status_filter=None):
    """
    Return all excursion events (optionally filtered to 'Active' or 'Resolved'),
    joined with medicine_name from the shipments table, newest first.
    """
    conn = get_connection()
    try:
        if status_filter in ("Active", "Resolved"):
            rows = conn.execute(
                """
                SELECT e.*, s.medicine_name
                FROM excursion_events e
                JOIN shipments s ON s.shipment_id = e.shipment_id
                WHERE e.status = ?
                ORDER BY e.id DESC
                """,
                (status_filter,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT e.*, s.medicine_name
                FROM excursion_events e
                JOIN shipments s ON s.shipment_id = e.shipment_id
                ORDER BY
                    CASE WHEN e.status = 'Active' THEN 0 ELSE 1 END,
                    e.id DESC
                """
            ).fetchall()
        return [_row_to_excursion_dict(r) for r in rows]
    finally:
        conn.close()


def get_active_excursion_for_shipment(shipment_id):
    """Return the currently active excursion dict for one shipment, or None."""
    conn = get_connection()
    try:
        row = conn.execute(
            """
            SELECT e.*, s.medicine_name
            FROM excursion_events e
            JOIN shipments s ON s.shipment_id = e.shipment_id
            WHERE e.shipment_id = ? AND e.status = 'Active'
            ORDER BY e.id DESC
            LIMIT 1
            """,
            (shipment_id,),
        ).fetchone()
        return _row_to_excursion_dict(row) if row else None
    finally:
        conn.close()


def get_shipment_monitoring_overview():
    """
    Return every shipment along with its latest temperature reading and
    any currently active excursion — powers the Excursion Dashboard overview.
    """
    conn = get_connection()
    try:
        shipments = conn.execute(
            "SELECT * FROM shipments ORDER BY id DESC"
        ).fetchall()
        result = []
        for s in shipments:
            latest = conn.execute(
                """
                SELECT temperature, humidity, is_excursion, recorded_at
                FROM sensor_readings
                WHERE shipment_id = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (s["shipment_id"],),
            ).fetchone()
            active = conn.execute(
                """
                SELECT e.*, sh.medicine_name
                FROM excursion_events e
                JOIN shipments sh ON sh.shipment_id = e.shipment_id
                WHERE e.shipment_id = ? AND e.status = 'Active'
                ORDER BY e.id DESC
                LIMIT 1
                """,
                (s["shipment_id"],),
            ).fetchone()

            if active is not None:
                live_status = "Excursion"
            elif latest is not None:
                live_status = "Normal"
            else:
                live_status = "No Readings"

            result.append(
                {
                    "shipment_id": s["shipment_id"],
                    "medicine_name": s["medicine_name"],
                    "min_temp": s["min_temp"],
                    "max_temp": s["max_temp"],
                    "latest_temp": latest["temperature"] if latest else None,
                    "latest_humidity": latest["humidity"] if latest else None,
                    "last_recorded_at": latest["recorded_at"] if latest else None,
                    "live_status": live_status,
                    "active_excursion": _row_to_excursion_dict(active) if active else None,
                }
            )
        return result
    finally:
        conn.close()


AUDIT_EVENT_TYPES = [
    ("SHIPMENT_CREATED", "Shipment Created"),
    ("SHIPMENT_UPDATED", "Shipment Updated"),
    ("MONITORING_READING", "Monitoring Reading"),
    ("EXCURSION_HIGH", "High-Temp Excursion"),
    ("EXCURSION_LOW", "Low-Temp Excursion"),
    ("EXCURSION_RESOLVED", "Excursion Resolved"),
]


def get_audit_logs(shipment_id="", event_type="", search="", order="asc"):
    """
    Query the permanent audit trail with optional shipment ID, event type,
    and free-text search filters. Defaults to chronological order (oldest -> newest).
    """
    clauses = []
    params = []

    if shipment_id:
        clauses.append("shipment_id = ?")
        params.append(shipment_id)

    if event_type:
        clauses.append("event_type = ?")
        params.append(event_type)

    if search:
        like_term = f"%{search}%"
        clauses.append("(shipment_id LIKE ? OR event_type LIKE ? OR description LIKE ?)")
        params.extend([like_term, like_term, like_term])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    sort_dir = "DESC" if str(order).lower() == "desc" else "ASC"

    conn = get_connection()
    try:
        rows = conn.execute(
            f"""
            SELECT id, shipment_id, event_type, event_date, event_time, recorded_at, description
            FROM audit_logs
            {where_sql}
            ORDER BY id {sort_dir}
            """,
            params,
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_audit_shipment_ids():
    """Return every distinct shipment_id present in audit_logs (for filter dropdown)."""
    conn = get_connection()
    try:
        rows = conn.execute(
            "SELECT DISTINCT shipment_id FROM audit_logs ORDER BY shipment_id ASC"
        ).fetchall()
        return [r["shipment_id"] for r in rows]
    finally:
        conn.close()


def get_audit_summary():
    """Return quick counts of audit records by category."""
    conn = get_connection()
    try:
        total = conn.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0]
        shipments = conn.execute(
            "SELECT COUNT(*) FROM audit_logs WHERE event_type IN ('SHIPMENT_CREATED', 'SHIPMENT_UPDATED')"
        ).fetchone()[0]
        readings = conn.execute(
            "SELECT COUNT(*) FROM audit_logs WHERE event_type = 'MONITORING_READING'"
        ).fetchone()[0]
        excursions = conn.execute(
            "SELECT COUNT(*) FROM audit_logs WHERE event_type IN ('EXCURSION_HIGH', 'EXCURSION_LOW', 'EXCURSION_RESOLVED')"
        ).fetchone()[0]
        return {
            "total": total,
            "shipments": shipments,
            "readings": readings,
            "excursions": excursions,
        }
    finally:
        conn.close()


def build_compliance_report_data(shipment_id, start_date="", end_date=""):
    """
    Module 6: Build a complete compliance report dictionary for one shipment
    using existing shipments, sensor_readings, excursion_events, and audit_logs.
    Supports optional inclusive date range filtering (YYYY-MM-DD).
    Returns None if the shipment does not exist.
    """
    conn = get_connection()
    try:
        shipment = conn.execute(
            "SELECT * FROM shipments WHERE shipment_id = ?",
            (shipment_id,),
        ).fetchone()
        if shipment is None:
            return None

        # 1. Monitoring readings inside date range
        reading_clauses = ["shipment_id = ?"]
        reading_params = [shipment_id]
        if start_date:
            reading_clauses.append("substr(recorded_at, 1, 10) >= ?")
            reading_params.append(start_date)
        if end_date:
            reading_clauses.append("substr(recorded_at, 1, 10) <= ?")
            reading_params.append(end_date)
        reading_where = " AND ".join(reading_clauses)

        summary_row = conn.execute(
            f"""
            SELECT
                COUNT(*) AS total_readings,
                SUM(CASE WHEN is_excursion = 0 THEN 1 ELSE 0 END) AS safe_readings,
                SUM(CASE WHEN is_excursion = 1 THEN 1 ELSE 0 END) AS excursion_readings,
                MIN(temperature) AS min_temp,
                AVG(temperature) AS avg_temp,
                MAX(temperature) AS max_temp,
                MIN(humidity) AS min_humidity,
                AVG(humidity) AS avg_humidity,
                MAX(humidity) AS max_humidity,
                MIN(recorded_at) AS first_reading_at,
                MAX(recorded_at) AS last_reading_at
            FROM sensor_readings
            WHERE {reading_where}
            """,
            reading_params,
        ).fetchone()

        total_readings = int(summary_row["total_readings"] or 0)
        monitoring_summary = {
            "total_readings": total_readings,
            "safe_readings": int(summary_row["safe_readings"] or 0),
            "excursion_readings": int(summary_row["excursion_readings"] or 0),
            "min_temp": round(float(summary_row["min_temp"]), 1) if total_readings else None,
            "avg_temp": round(float(summary_row["avg_temp"]), 1) if total_readings else None,
            "max_temp": round(float(summary_row["max_temp"]), 1) if total_readings else None,
            "min_humidity": round(float(summary_row["min_humidity"]), 1) if total_readings else None,
            "avg_humidity": round(float(summary_row["avg_humidity"]), 1) if total_readings else None,
            "max_humidity": round(float(summary_row["max_humidity"]), 1) if total_readings else None,
            "first_reading_at": summary_row["first_reading_at"],
            "last_reading_at": summary_row["last_reading_at"],
        }

        # 2. Excursion events inside date range (matched by event start date)
        exc_clauses = ["e.shipment_id = ?"]
        exc_params = [shipment_id]
        if start_date:
            exc_clauses.append("substr(e.started_at, 1, 10) >= ?")
            exc_params.append(start_date)
        if end_date:
            exc_clauses.append("substr(e.started_at, 1, 10) <= ?")
            exc_params.append(end_date)
        exc_where = " AND ".join(exc_clauses)

        exc_rows = conn.execute(
            f"""
            SELECT e.*, s.medicine_name
            FROM excursion_events e
            JOIN shipments s ON s.shipment_id = e.shipment_id
            WHERE {exc_where}
            ORDER BY e.id ASC
            """,
            exc_params,
        ).fetchall()
        excursions = [_row_to_excursion_dict(r) for r in exc_rows]
        active_excursions = [e for e in excursions if e["status"] == "Active"]
        resolved_excursions = [e for e in excursions if e["status"] == "Resolved"]
        total_exc_seconds = sum(int(e["duration_seconds"] or 0) for e in excursions)

        # 3. Relevant audit trail records inside date range (chronological)
        audit_clauses = ["shipment_id = ?"]
        audit_params = [shipment_id]
        if start_date:
            audit_clauses.append("event_date >= ?")
            audit_params.append(start_date)
        if end_date:
            audit_clauses.append("event_date <= ?")
            audit_params.append(end_date)
        audit_where = " AND ".join(audit_clauses)

        audit_rows = conn.execute(
            f"""
            SELECT id, shipment_id, event_type, event_date, event_time, recorded_at, description
            FROM audit_logs
            WHERE {audit_where}
            ORDER BY id ASC
            """,
            audit_params,
        ).fetchall()
        audit_records = [dict(r) for r in audit_rows]

        # 4. Determine final shipment compliance status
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

        event_labels = dict(AUDIT_EVENT_TYPES)
        return {
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "start_date": start_date,
            "end_date": end_date,
            "date_range_label": (
                f"{start_date or 'Beginning'} to {end_date or 'Latest'}"
                if (start_date or end_date)
                else "All Recorded Dates"
            ),
            "shipment": dict(shipment),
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
            "event_labels": event_labels,
            "compliance": compliance,
        }
    finally:
        conn.close()


def get_readings_for_shipment(shipment_id, limit=30):
    """
    Return the most recent readings for a shipment in chronological order
    (oldest -> newest), which makes plotting left-to-right line charts easy.
    """
    conn = get_connection()
    try:
        rows = conn.execute(
            """
            SELECT
                id,
                shipment_id,
                temperature,
                humidity,
                is_excursion,
                source,
                recorded_at
            FROM (
                SELECT *
                FROM sensor_readings
                WHERE shipment_id = ?
                ORDER BY id DESC
                LIMIT ?
            )
            ORDER BY id ASC
            """,
            (shipment_id, int(limit)),
        ).fetchall()
        return [
            {
                "id": r["id"],
                "shipment_id": r["shipment_id"],
                "temperature": r["temperature"],
                "humidity": r["humidity"],
                "is_excursion": bool(r["is_excursion"]),
                "source": r["source"],
                "recorded_at": r["recorded_at"],
            }
            for r in rows
        ]
    finally:
        conn.close()
