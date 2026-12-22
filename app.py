"""
Cold-Chain Excursion Detection and Regulatory Audit-Trail System
Python Flask Backend

- Phase 1: Homepage ("/") — kept intact with sample preview data
- Module 2: Shipment Management ("/shipments") — backed by SQLite
- Module 3: Temperature & Humidity Monitoring ("/monitoring") — live simulation + SQLite
- Module 4: Automatic Excursion Detection ("/excursions") — active & resolved log
- Module 5: Regulatory Audit Trail ("/audit") — permanent, read-only log
- Module 6: Compliance Report Generation ("/reports") — preview & PDF download
- Module 7: AWS DynamoDB Integration — switchable backend via STORAGE_BACKEND env var
"""

import os
import random
import re
import sqlite3
from datetime import date

from dotenv import load_dotenv
from flask import Flask, flash, jsonify, redirect, render_template, request, send_file, url_for

# Load optional local .env file (never commit real AWS keys!)
load_dotenv()

# Choose storage backend via environment variable:
#   STORAGE_BACKEND=sqlite   (default — keeps local coldchain.db working)
#   STORAGE_BACKEND=dynamodb (uses AWS DynamoDB via Boto3)
STORAGE_BACKEND = os.environ.get("STORAGE_BACKEND", "sqlite").strip().lower()

if STORAGE_BACKEND == "dynamodb":
    import dynamodb_db as db
else:
    STORAGE_BACKEND = "sqlite"
    import database as db

AUDIT_EVENT_TYPES = db.AUDIT_EVENT_TYPES
add_sensor_reading = db.add_sensor_reading
add_shipment = db.add_shipment
build_compliance_report_data = db.build_compliance_report_data
classify_temperature = db.classify_temperature
format_duration = db.format_duration
get_active_excursion_for_shipment = db.get_active_excursion_for_shipment
get_all_shipments = db.get_all_shipments
get_audit_logs = db.get_audit_logs
get_audit_shipment_ids = db.get_audit_shipment_ids
get_audit_summary = db.get_audit_summary
get_excursion_events = db.get_excursion_events
get_readings_for_shipment = db.get_readings_for_shipment
get_shipment_by_id = db.get_shipment_by_id
get_shipment_monitoring_overview = db.get_shipment_monitoring_overview
init_db = db.init_db

from pdf_report import generate_compliance_pdf

# Create the Flask application instance
app = Flask(__name__)

# Required for Flask flash messages (replace via environment variable in production)
app.secret_key = os.environ.get("FLASK_SECRET_KEY", "dev-coldchain-local-secret")

# Make sure the local SQLite database and table exist when the app starts
init_db()


@app.route("/")
def home():
    """Render the main homepage at http://127.0.0.1:5000/."""

    # Sample summary numbers for the Dashboard Overview cards
    # (Later, these will come from a real database.)
    overview = {
        "active_shipments": 12,
        "within_range": 10,
        "excursions_detected": 2,
        "audit_events": 48,
    }

    # Sample shipment records for the Shipment Management section
    shipments = [
        {
            "id": "SHP-1001",
            "product": "mRNA Vaccine Batch A",
            "route": "Mumbai → Delhi",
            "target_range": "2°C – 8°C",
            "current_temp": "4.6°C",
            "status": "Normal",
            "status_class": "status-normal",
        },
        {
            "id": "SHP-1002",
            "product": "Insulin Vials Lot 42",
            "route": "Hyderabad → Bengaluru",
            "target_range": "2°C – 8°C",
            "current_temp": "9.3°C",
            "status": "Excursion",
            "status_class": "status-excursion",
        },
        {
            "id": "SHP-1003",
            "product": "Biologics Serum B",
            "route": "Pune → Chennai",
            "target_range": "2°C – 8°C",
            "current_temp": "7.5°C",
            "status": "Warning",
            "status_class": "status-warning",
        },
        {
            "id": "SHP-1004",
            "product": "Blood Plasma Units",
            "route": "Kolkata → Ahmedabad",
            "target_range": "2°C – 8°C",
            "current_temp": "3.9°C",
            "status": "Normal",
            "status_class": "status-normal",
        },
    ]

    # Sample temperature readings for the Temperature Monitoring section
    # Scale used in the chart is 0°C to 12°C (safe band: 2°C – 8°C)
    readings = [
        {"time": "08:00", "sensor": "SNS-04", "shipment": "SHP-1002", "temp": 4.2, "status": "Normal"},
        {"time": "10:00", "sensor": "SNS-04", "shipment": "SHP-1002", "temp": 5.1, "status": "Normal"},
        {"time": "12:00", "sensor": "SNS-04", "shipment": "SHP-1002", "temp": 6.4, "status": "Normal"},
        {"time": "14:00", "sensor": "SNS-04", "shipment": "SHP-1002", "temp": 9.3, "status": "Excursion"},
        {"time": "16:00", "sensor": "SNS-04", "shipment": "SHP-1002", "temp": 10.1, "status": "Excursion"},
        {"time": "18:00", "sensor": "SNS-04", "shipment": "SHP-1002", "temp": 7.2, "status": "Normal"},
        {"time": "20:00", "sensor": "SNS-04", "shipment": "SHP-1002", "temp": 4.8, "status": "Normal"},
    ]

    # Send the HTML template along with our sample data to the browser
    return render_template(
        "index.html",
        overview=overview,
        shipments=shipments,
        readings=readings,
    )


@app.route("/shipments", methods=["GET", "POST"])
def shipments_page():
    """
    Module 2: Shipment Management page at http://127.0.0.1:5000/shipments.
    - GET:  Displays the add-shipment form and all saved shipments.
    - POST: Validates the submitted form and saves the shipment to SQLite.
    """
    # Holds typed values so the user doesn't lose them if validation fails
    form_data = {}

    if request.method == "POST":
        shipment_id = request.form.get("shipment_id", "").strip()
        medicine_name = request.form.get("medicine_name", "").strip()
        source_location = request.form.get("source_location", "").strip()
        destination = request.form.get("destination", "").strip()
        dispatch_date_str = request.form.get("dispatch_date", "").strip()
        expected_delivery_str = request.form.get("expected_delivery_date", "").strip()
        min_temp_str = request.form.get("min_temp", "").strip()
        max_temp_str = request.form.get("max_temp", "").strip()

        form_data = {
            "shipment_id": shipment_id,
            "medicine_name": medicine_name,
            "source_location": source_location,
            "destination": destination,
            "dispatch_date": dispatch_date_str,
            "expected_delivery_date": expected_delivery_str,
            "min_temp": min_temp_str,
            "max_temp": max_temp_str,
        }

        # 1. Check that every required field is filled in
        if not all(form_data.values()):
            flash("Please fill in all required shipment fields.", "error")
            return render_template(
                "shipments.html",
                shipments=get_all_shipments(),
                form_data=form_data,
            ), 400

        # 2. Validate dates
        try:
            dispatch_date = date.fromisoformat(dispatch_date_str)
            expected_delivery_date = date.fromisoformat(expected_delivery_str)
        except ValueError:
            flash("Please enter valid dispatch and expected delivery dates.", "error")
            return render_template(
                "shipments.html",
                shipments=get_all_shipments(),
                form_data=form_data,
            ), 400

        if expected_delivery_date < dispatch_date:
            flash("Expected delivery date cannot be earlier than the dispatch date.", "error")
            return render_template(
                "shipments.html",
                shipments=get_all_shipments(),
                form_data=form_data,
            ), 400

        # 3. Validate temperature limits
        try:
            min_temp = float(min_temp_str)
            max_temp = float(max_temp_str)
        except ValueError:
            flash("Permitted minimum and maximum temperatures must be valid numbers.", "error")
            return render_template(
                "shipments.html",
                shipments=get_all_shipments(),
                form_data=form_data,
            ), 400

        if min_temp >= max_temp:
            flash("Permitted minimum temperature must be lower than maximum temperature.", "error")
            return render_template(
                "shipments.html",
                shipments=get_all_shipments(),
                form_data=form_data,
            ), 400

        # 4. Save the shipment to the local SQLite database
        try:
            add_shipment(
                shipment_id=shipment_id,
                medicine_name=medicine_name,
                source_location=source_location,
                destination=destination,
                dispatch_date=dispatch_date_str,
                expected_delivery_date=expected_delivery_str,
                min_temp=min_temp,
                max_temp=max_temp,
            )
            flash(f"Shipment '{shipment_id}' saved successfully!", "success")
            # Redirect prevents duplicate submissions if the user refreshes the page
            return redirect(url_for("shipments_page"))
        except sqlite3.IntegrityError:
            flash(
                f"Shipment ID '{shipment_id}' already exists. Please use a unique ID.",
                "error",
            )
            return render_template(
                "shipments.html",
                shipments=get_all_shipments(),
                form_data=form_data,
            ), 409

    # GET request: load and display all saved shipments
    return render_template(
        "shipments.html",
        shipments=get_all_shipments(),
        form_data=form_data,
    )


def _is_temperature_excursion(temp, min_temp, max_temp):
    """Return True if a temperature reading falls outside the permitted range."""
    return temp < min_temp or temp > max_temp


def _generate_simulated_reading(min_temp, max_temp, mode="auto"):
    """
    Create realistic simulated temperature and humidity values for a shipment.
    - mode == 'auto': usually stays safely inside [min_temp, max_temp]
    - mode == 'safe': always stays safely inside [min_temp, max_temp]
    - mode == 'excursion': intentionally exceeds max_temp or drops below min_temp
    """
    span = max(max_temp - min_temp, 1.0)
    margin = min(0.3, span * 0.1)

    if mode == "excursion":
        # Push temperature clearly outside the safe band (usually too warm)
        if random.random() < 0.8:
            temp = max_temp + random.uniform(1.2, 3.8)
        else:
            temp = min_temp - random.uniform(1.0, 2.8)
        humidity = random.uniform(68.0, 86.0)
        source = "simulated_excursion"
    else:
        # 'safe' or 'auto' (auto stays within range for realistic steady monitoring)
        temp = random.uniform(min_temp + margin, max_temp - margin)
        humidity = random.uniform(42.0, 62.0)
        source = "auto"

    return round(temp, 1), round(humidity, 1), source


def _build_excursion_dashboard_data(status_filter="all"):
    """Collect KPIs, per-shipment live status, and excursion event rows."""
    all_events = get_excursion_events()
    active_events = [e for e in all_events if e["status"] == "Active"]
    resolved_events = [e for e in all_events if e["status"] == "Resolved"]
    high_count = sum(1 for e in all_events if e["excursion_type"] == "High")
    low_count = sum(1 for e in all_events if e["excursion_type"] == "Low")

    if status_filter == "active":
        filtered_events = active_events
    elif status_filter == "resolved":
        filtered_events = resolved_events
    else:
        filtered_events = all_events

    return {
        "summary": {
            "active_count": len(active_events),
            "resolved_count": len(resolved_events),
            "high_count": high_count,
            "low_count": low_count,
            "total_count": len(all_events),
        },
        "shipments_status": get_shipment_monitoring_overview(),
        "events": filtered_events,
        "active_events": active_events,
        "status_filter": status_filter,
    }


@app.route("/monitoring")
def monitoring_page():
    """
    Module 3: Temperature and Humidity Monitoring Dashboard.
    Users can pick any saved shipment using the dropdown (?shipment_id=...).
    """
    shipments = get_all_shipments()
    selected_id = request.args.get("shipment_id", "").strip()

    selected_shipment = None
    initial_readings = []
    active_excursion = None

    if shipments:
        if selected_id:
            selected_shipment = get_shipment_by_id(selected_id)
        if selected_shipment is None:
            selected_shipment = shipments[0]
        initial_readings = get_readings_for_shipment(selected_shipment["shipment_id"], limit=30)
        active_excursion = get_active_excursion_for_shipment(selected_shipment["shipment_id"])

    return render_template(
        "monitoring.html",
        shipments=shipments,
        selected_shipment=selected_shipment,
        initial_readings=initial_readings,
        active_excursion=active_excursion,
    )


@app.route("/excursions")
def excursions_page():
    """Module 4: Automatic Temperature Excursion Detection Dashboard."""
    status_filter = request.args.get("status", "all").lower()
    if status_filter not in ("all", "active", "resolved"):
        status_filter = "all"

    data = _build_excursion_dashboard_data(status_filter=status_filter)
    return render_template("excursions.html", **data)


@app.route("/api/excursions", methods=["GET"])
def api_excursions():
    """Return live excursion summary, per-shipment status, and events as JSON."""
    status_filter = request.args.get("status", "all").lower()
    if status_filter not in ("all", "active", "resolved"):
        status_filter = "all"

    data = _build_excursion_dashboard_data(status_filter=status_filter)
    return jsonify(data)


@app.route("/audit", methods=["GET"])
def audit_page():
    """
    Module 5: Permanent, read-only Regulatory Audit Trail.
    No edit or delete routes exist for audit records by design.
    """
    shipment_id = request.args.get("shipment_id", "").strip()
    event_type = request.args.get("event_type", "").strip()
    search = request.args.get("q", "").strip()
    order = request.args.get("order", "asc").strip().lower()
    if order not in ("asc", "desc"):
        order = "asc"

    logs = get_audit_logs(
        shipment_id=shipment_id,
        event_type=event_type,
        search=search,
        order=order,
    )
    event_labels = dict(AUDIT_EVENT_TYPES)

    return render_template(
        "audit.html",
        logs=logs,
        summary=get_audit_summary(),
        shipment_ids=get_audit_shipment_ids(),
        event_types=AUDIT_EVENT_TYPES,
        event_labels=event_labels,
        filters={
            "shipment_id": shipment_id,
            "event_type": event_type,
            "q": search,
            "order": order,
        },
    )


def _validate_report_dates(start_date_str, end_date_str):
    """Validate optional YYYY-MM-DD report filter dates. Returns error message or None."""
    start_dt = None
    end_dt = None
    if start_date_str:
        try:
            start_dt = date.fromisoformat(start_date_str)
        except ValueError:
            return "Start date must be a valid date (YYYY-MM-DD)."
    if end_date_str:
        try:
            end_dt = date.fromisoformat(end_date_str)
        except ValueError:
            return "End date must be a valid date (YYYY-MM-DD)."
    if start_dt and end_dt and end_dt < start_dt:
        return "End date cannot be earlier than start date."
    return None


@app.route("/reports", methods=["GET"])
def reports_page():
    """Module 6: Compliance Report preview page with shipment & date range filters."""
    shipments = get_all_shipments()
    selected_id = request.args.get("shipment_id", "").strip()
    start_date = request.args.get("start_date", "").strip()
    end_date = request.args.get("end_date", "").strip()

    date_error = _validate_report_dates(start_date, end_date)
    if date_error:
        flash(date_error, "error")
        start_date = ""
        end_date = ""

    report = None
    if shipments:
        if selected_id:
            report = build_compliance_report_data(selected_id, start_date, end_date)
        if report is None:
            report = build_compliance_report_data(
                shipments[0]["shipment_id"], start_date, end_date
            )

    return render_template(
        "reports.html",
        shipments=shipments,
        report=report,
        filters={
            "shipment_id": report["shipment"]["shipment_id"] if report else "",
            "start_date": start_date,
            "end_date": end_date,
        },
    )


@app.route("/reports/<shipment_id>/pdf", methods=["GET"])
def download_compliance_report_pdf(shipment_id):
    """Generate and download a PDF compliance report for one shipment."""
    start_date = request.args.get("start_date", "").strip()
    end_date = request.args.get("end_date", "").strip()

    date_error = _validate_report_dates(start_date, end_date)
    if date_error:
        return date_error, 400

    report = build_compliance_report_data(shipment_id, start_date, end_date)
    if report is None:
        return f"Shipment '{shipment_id}' not found.", 404

    pdf_buffer = generate_compliance_pdf(report)
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", shipment_id)
    filename = f"compliance_report_{safe_id}.pdf"
    return send_file(
        pdf_buffer,
        mimetype="application/pdf",
        as_attachment=True,
        download_name=filename,
    )


@app.route("/api/storage-status", methods=["GET"])
def api_storage_status():
    """Return active storage backend metadata (never exposes any credentials)."""
    info = {
        "backend": STORAGE_BACKEND,
        "region": os.environ.get("AWS_DEFAULT_REGION") or os.environ.get("AWS_REGION") or "ap-south-1",
    }
    if STORAGE_BACKEND == "dynamodb":
        try:
            info["dynamodb"] = db.check_connection()
        except Exception as exc:
            info["dynamodb"] = {"connected": False, "error": str(exc)}
    else:
        info["sqlite_file"] = "coldchain.db"
    return jsonify(info)


@app.route("/api/monitoring/<shipment_id>/readings", methods=["GET"])
def api_get_readings(shipment_id):
    """Return the selected shipment's details and recent saved readings as JSON."""
    shipment = get_shipment_by_id(shipment_id)
    if shipment is None:
        return jsonify({"error": f"Shipment '{shipment_id}' not found."}), 404

    readings = get_readings_for_shipment(shipment_id, limit=30)
    return jsonify(
        {
            "shipment": {
                "shipment_id": shipment["shipment_id"],
                "medicine_name": shipment["medicine_name"],
                "min_temp": shipment["min_temp"],
                "max_temp": shipment["max_temp"],
            },
            "readings": readings,
            "active_excursion": get_active_excursion_for_shipment(shipment_id),
        }
    )


@app.route("/api/monitoring/<shipment_id>/simulate", methods=["POST"])
def api_simulate_reading(shipment_id):
    """Generate one simulated reading, save it to SQLite, and return it as JSON."""
    shipment = get_shipment_by_id(shipment_id)
    if shipment is None:
        return jsonify({"error": f"Shipment '{shipment_id}' not found."}), 404

    payload = request.get_json(silent=True) or {}
    mode = str(payload.get("mode", "auto")).lower()
    if mode not in ("auto", "safe", "excursion"):
        mode = "auto"

    temp, humidity, source = _generate_simulated_reading(
        shipment["min_temp"], shipment["max_temp"], mode=mode
    )
    exc_type = classify_temperature(temp, shipment["min_temp"], shipment["max_temp"])
    is_excursion = exc_type is not None
    saved = add_sensor_reading(
        shipment_id=shipment_id,
        temperature=temp,
        humidity=humidity,
        is_excursion=is_excursion,
        source=source,
    )
    return jsonify({"reading": saved}), 201


@app.route("/api/monitoring/<shipment_id>/manual", methods=["POST"])
def api_manual_reading(shipment_id):
    """Save a user-entered test temperature & humidity reading to SQLite."""
    shipment = get_shipment_by_id(shipment_id)
    if shipment is None:
        return jsonify({"error": f"Shipment '{shipment_id}' not found."}), 404

    payload = request.get_json(silent=True) or request.form
    temp_raw = payload.get("temperature")
    humidity_raw = payload.get("humidity")

    try:
        temperature = float(temp_raw)
        humidity = float(humidity_raw)
    except (TypeError, ValueError):
        return jsonify({"error": "Temperature and humidity must be valid numbers."}), 400

    if humidity < 0 or humidity > 100:
        return jsonify({"error": "Humidity must be between 0% and 100%."}), 400

    exc_type = classify_temperature(
        temperature, shipment["min_temp"], shipment["max_temp"]
    )
    is_excursion = exc_type is not None
    saved = add_sensor_reading(
        shipment_id=shipment_id,
        temperature=temperature,
        humidity=humidity,
        is_excursion=is_excursion,
        source="manual",
    )
    return jsonify({"reading": saved}), 201


if __name__ == "__main__":
    # debug=True reloads the server automatically when you edit code
    # and shows helpful error messages during learning/development.
    app.run(debug=True)
