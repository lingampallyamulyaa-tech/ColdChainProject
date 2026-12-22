"""
Cold-Chain Excursion Detection and Regulatory Audit-Trail System
Module 6: PDF Compliance Report Generator (powered by ReportLab)

Creates a clean, multi-page A4 regulatory PDF entirely in memory (BytesIO)
so Flask can stream it straight to the user's browser as a download.
"""

import io
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    HRFlowable,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

# Brand & status colors matching our web UI theme
NAVY = colors.HexColor("#0F2942")
TEAL = colors.HexColor("#0EA5A4")
SLATE = colors.HexColor("#475569")
LIGHT_BG = colors.HexColor("#F8FAFC")
BORDER = colors.HexColor("#CBD5E1")
ROW_ALERT = colors.HexColor("#FFF5F5")

STATUS_COLORS = {
    "Compliant": (colors.HexColor("#D1FAE5"), colors.HexColor("#047857")),
    "Compliant with Deviations": (colors.HexColor("#FEF3C7"), colors.HexColor("#B45309")),
    "Non-Compliant": (colors.HexColor("#FEE2E2"), colors.HexColor("#B91C1C")),
    "Pending Data": (colors.HexColor("#E2E8F0"), colors.HexColor("#475569")),
}


def _safe_text(value):
    """
    Replace Unicode arrows/dashes not included in ReportLab's built-in Helvetica
    font so the PDF never renders missing-glyph boxes, then XML-escape for Paragraph.
    """
    text = str(value if value is not None else "")
    text = text.replace("→", "->").replace("–", "-").replace("—", "-")
    text = text.replace("▲", "High").replace("▼", "Low")
    return escape(text)


def _draw_page_footer(canvas, doc, generated_at, shipment_id):
    """Draw a crisp regulatory footer with page number on every PDF page."""
    canvas.saveState()
    page_w, _ = A4
    canvas.setStrokeColor(BORDER)
    canvas.setLineWidth(0.6)
    canvas.line(18 * mm, 14 * mm, page_w - 18 * mm, 14 * mm)

    canvas.setFont("Helvetica", 8)
    canvas.setFillColor(SLATE)
    canvas.drawString(
        18 * mm,
        9.5 * mm,
        f"ColdChain Guard  |  Compliance Report: {shipment_id}  |  Generated: {generated_at}",
    )
    canvas.drawRightString(page_w - 18 * mm, 9.5 * mm, f"Page {doc.page}")
    canvas.restoreState()


def generate_compliance_pdf(report):
    """
    Build a complete PDF compliance report from build_compliance_report_data() output.
    Returns a rewound io.BytesIO buffer ready for Flask's send_file().
    """
    buffer = io.BytesIO()
    shipment = report["shipment"]
    monitoring = report["monitoring"]
    excursions = report["excursions"]
    exc_summary = report["excursion_summary"]
    audit_records = report["audit_records"]
    event_labels = report["event_labels"]
    compliance = report["compliance"]

    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=16 * mm,
        bottomMargin=20 * mm,
        title=f"Compliance Report - {shipment['shipment_id']}",
        author="ColdChain Guard",
    )
    content_width = A4[0] - 36 * mm

    styles = getSampleStyleSheet()
    title_style = ParagraphStyle(
        "ReportTitle",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=16,
        textColor=colors.white,
        leading=20,
        spaceAfter=3,
    )
    subtitle_style = ParagraphStyle(
        "ReportSubtitle",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        textColor=colors.HexColor("#DBEAFE"),
        leading=12,
    )
    section_style = ParagraphStyle(
        "SectionHeading",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=11.5,
        textColor=NAVY,
        spaceBefore=12,
        spaceAfter=6,
    )
    body_style = ParagraphStyle(
        "BodySmall",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8.5,
        textColor=colors.HexColor("#0F172A"),
        leading=11.5,
    )
    cell_bold_style = ParagraphStyle(
        "CellBold",
        parent=body_style,
        fontName="Helvetica-Bold",
        textColor=NAVY,
    )
    note_style = ParagraphStyle(
        "NoteStyle",
        parent=body_style,
        textColor=SLATE,
        fontSize=8.5,
    )

    story = []

    # 1. Header Banner
    header_table = Table(
        [
            [
                Paragraph("COLD-CHAIN COMPLIANCE REPORT", title_style),
            ],
            [
                Paragraph(
                    _safe_text(
                        "Cold-Chain Excursion Detection & Regulatory Audit-Trail System  |  "
                        f"Report Period: {report['date_range_label']}  |  Generated: {report['generated_at']}"
                    ),
                    subtitle_style,
                ),
            ],
        ],
        colWidths=[content_width],
    )
    header_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), NAVY),
                ("LEFTPADDING", (0, 0), (-1, -1), 14),
                ("RIGHTPADDING", (0, 0), (-1, -1), 14),
                ("TOPPADDING", (0, 0), (0, 0), 12),
                ("BOTTOMPADDING", (0, -1), (-1, -1), 12),
                ("TOPPADDING", (0, 1), (0, 1), 0),
                ("BOTTOMPADDING", (0, 0), (0, 0), 2),
                ("LINEBELOW", (0, -1), (-1, -1), 3, TEAL),
            ]
        )
    )
    story.append(header_table)
    story.append(Spacer(1, 10))

    # 2. Final Compliance Status Banner
    bg_color, fg_color = STATUS_COLORS.get(
        compliance["label"], (colors.HexColor("#E2E8F0"), SLATE)
    )
    status_title_style = ParagraphStyle(
        "StatusTitle",
        parent=body_style,
        fontName="Helvetica-Bold",
        fontSize=11,
        textColor=fg_color,
        spaceAfter=2,
    )
    status_reason_style = ParagraphStyle(
        "StatusReason",
        parent=body_style,
        fontSize=8.8,
        textColor=fg_color,
    )
    status_box = Table(
        [
            [
                Paragraph(_safe_text(f"FINAL COMPLIANCE STATUS: {compliance['label'].upper()}"), status_title_style),
            ],
            [
                Paragraph(_safe_text(compliance["reason"]), status_reason_style),
            ],
        ],
        colWidths=[content_width],
    )
    status_box.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), bg_color),
                ("BOX", (0, 0), (-1, -1), 1, fg_color),
                ("LEFTPADDING", (0, 0), (-1, -1), 12),
                ("RIGHTPADDING", (0, 0), (-1, -1), 12),
                ("TOPPADDING", (0, 0), (0, 0), 9),
                ("BOTTOMPADDING", (0, -1), (-1, -1), 9),
                ("TOPPADDING", (0, 1), (0, 1), 1),
                ("BOTTOMPADDING", (0, 0), (0, 0), 1),
            ]
        )
    )
    story.append(status_box)

    # 3. Shipment Details Table
    story.append(Paragraph("1. Shipment Information & Permitted Limits", section_style))
    details_data = [
        [
            Paragraph("Shipment ID", cell_bold_style),
            Paragraph(_safe_text(shipment["shipment_id"]), body_style),
            Paragraph("Medicine Name", cell_bold_style),
            Paragraph(_safe_text(shipment["medicine_name"]), body_style),
        ],
        [
            Paragraph("Source Location", cell_bold_style),
            Paragraph(_safe_text(shipment["source_location"]), body_style),
            Paragraph("Destination", cell_bold_style),
            Paragraph(_safe_text(shipment["destination"]), body_style),
        ],
        [
            Paragraph("Dispatch Date", cell_bold_style),
            Paragraph(_safe_text(shipment["dispatch_date"]), body_style),
            Paragraph("Expected Delivery", cell_bold_style),
            Paragraph(_safe_text(shipment["expected_delivery_date"]), body_style),
        ],
        [
            Paragraph("Permitted Min Temp", cell_bold_style),
            Paragraph(f"{float(shipment['min_temp']):.1f}°C", body_style),
            Paragraph("Permitted Max Temp", cell_bold_style),
            Paragraph(f"{float(shipment['max_temp']):.1f}°C", body_style),
        ],
    ]
    details_table = Table(
        details_data,
        colWidths=[content_width * 0.21, content_width * 0.29, content_width * 0.22, content_width * 0.28],
    )
    details_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, -1), LIGHT_BG),
                ("BACKGROUND", (2, 0), (2, -1), LIGHT_BG),
                ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 7),
                ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                ("TOPPADDING", (0, 0), (-1, -1), 6),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    story.append(details_table)

    # 4. Temperature & Humidity Monitoring Summary
    story.append(Paragraph("2. Temperature & Humidity Monitoring Summary", section_style))

    def fmt_val(val, unit):
        return f"{val:.1f}{unit}" if val is not None else "N/A"

    mon_data = [
        ["Metric", "Value", "Metric", "Value"],
        [
            "Total Readings Recorded",
            str(monitoring["total_readings"]),
            "Readings Within Range",
            str(monitoring["safe_readings"]),
        ],
        [
            "Out-of-Range Readings",
            str(monitoring["excursion_readings"]),
            "Total Excursions (Events)",
            f"{exc_summary['total']} ({exc_summary['active']} active, {exc_summary['resolved']} resolved)",
        ],
        [
            "Min / Avg / Max Temp",
            f"{fmt_val(monitoring['min_temp'], '°C')}  /  {fmt_val(monitoring['avg_temp'], '°C')}  /  {fmt_val(monitoring['max_temp'], '°C')}",
            "Min / Avg / Max Humidity",
            f"{fmt_val(monitoring['min_humidity'], '%')}  /  {fmt_val(monitoring['avg_humidity'], '%')}  /  {fmt_val(monitoring['max_humidity'], '%')}",
        ],
        [
            "First Reading in Range",
            _safe_text(monitoring["first_reading_at"] or "N/A"),
            "Latest Reading in Range",
            _safe_text(monitoring["last_reading_at"] or "N/A"),
        ],
    ]
    mon_table = Table(
        mon_data,
        colWidths=[content_width * 0.25, content_width * 0.25, content_width * 0.25, content_width * 0.25],
    )
    mon_table.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), NAVY),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 8.2),
                ("BACKGROUND", (0, 1), (0, -1), LIGHT_BG),
                ("BACKGROUND", (2, 1), (2, -1), LIGHT_BG),
                ("FONTNAME", (0, 1), (0, -1), "Helvetica-Bold"),
                ("FONTNAME", (2, 1), (2, -1), "Helvetica-Bold"),
                ("TEXTCOLOR", (0, 1), (0, -1), NAVY),
                ("TEXTCOLOR", (2, 1), (2, -1), NAVY),
                ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
                ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story.append(mon_table)

    # 5. Detected Excursions & Duration
    story.append(
        Paragraph(
            f"3. Detected Excursions & Duration (Total Time Outside Range: {exc_summary['total_duration_label']})",
            section_style,
        )
    )
    if excursions:
        exc_rows = [
            ["Type", "Start / Peak Temp", "Started At", "Resolved At", "Duration", "Status"]
        ]
        exc_style_cmds = [
            ("BACKGROUND", (0, 0), (-1, 0), NAVY),
            ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
            ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("FONTSIZE", (0, 0), (-1, -1), 8),
            ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ("TOPPADDING", (0, 0), (-1, -1), 5),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
        ]
        for idx, e in enumerate(excursions, start=1):
            exc_rows.append(
                [
                    _safe_text(e["excursion_type"]),
                    f"{float(e['start_temp']):.1f}°C / {float(e['peak_temp']):.1f}°C",
                    _safe_text(e["started_at"]),
                    _safe_text(e["resolved_at"] or "Ongoing"),
                    _safe_text(e["duration_label"]),
                    _safe_text(e["status"]),
                ]
            )
            if e["status"] == "Active":
                exc_style_cmds.append(("BACKGROUND", (0, idx), (-1, idx), ROW_ALERT))

        exc_table = Table(
            exc_rows,
            colWidths=[
                content_width * 0.11,
                content_width * 0.20,
                content_width * 0.22,
                content_width * 0.22,
                content_width * 0.12,
                content_width * 0.13,
            ],
            repeatRows=1,
        )
        exc_table.setStyle(TableStyle(exc_style_cmds))
        story.append(exc_table)
    else:
        story.append(
            Paragraph(
                "No temperature excursions were detected for this shipment during the selected period.",
                note_style,
            )
        )

    # 6. Relevant Audit Trail Records
    story.append(
        Paragraph(
            f"4. Relevant Audit Trail Records ({len(audit_records)} event(s))",
            section_style,
        )
    )
    if audit_records:
        audit_rows = [["#", "Date", "Time", "Event Type", "Description"]]
        for log in audit_records:
            label = event_labels.get(log["event_type"], log["event_type"])
            audit_rows.append(
                [
                    str(log["id"]),
                    _safe_text(log["event_date"]),
                    _safe_text(log["event_time"]),
                    Paragraph(_safe_text(label), body_style),
                    Paragraph(_safe_text(log["description"]), body_style),
                ]
            )

        audit_table = Table(
            audit_rows,
            colWidths=[
                content_width * 0.06,
                content_width * 0.13,
                content_width * 0.11,
                content_width * 0.20,
                content_width * 0.50,
            ],
            repeatRows=1,
        )
        audit_table.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, 0), NAVY),
                    ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                    ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                    ("FONTSIZE", (0, 0), (-1, 0), 8),
                    ("FONTSIZE", (0, 1), (2, -1), 7.8),
                    ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, LIGHT_BG]),
                    ("GRID", (0, 0), (-1, -1), 0.5, BORDER),
                    ("VALIGN", (0, 0), (-1, -1), "TOP"),
                    ("LEFTPADDING", (0, 0), (-1, -1), 5),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        story.append(audit_table)
    else:
        story.append(
            Paragraph(
                "No audit trail records found for this shipment in the selected date range.",
                note_style,
            )
        )

    story.append(Spacer(1, 12))
    story.append(HRFlowable(width="100%", thickness=0.6, color=BORDER))
    story.append(Spacer(1, 5))
    story.append(
        Paragraph(
            _safe_text(
                "This report is generated automatically from immutable audit records and stored sensor data "
                "inside ColdChain Guard (coldchain.db). Simulated sensor data is used for demonstration purposes."
            ),
            note_style,
        )
    )

    def on_page(canvas, document):
        _draw_page_footer(canvas, document, report["generated_at"], shipment["shipment_id"])

    doc.build(story, onFirstPage=on_page, onLaterPages=on_page)
    buffer.seek(0)
    return buffer
