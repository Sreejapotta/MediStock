"""Reports & Analytics routes: 6 report scopes, date filters, Chart.js, and CSV/PDF exports."""

from collections import defaultdict
import csv
import io
from datetime import datetime, timezone
from flask import Blueprint, Response, current_app, flash, g, redirect, render_template, request, url_for
from fpdf import FPDF
from fpdf.enums import XPos, YPos

from app.auth.decorators import login_required
from app.aws_services.s3_service import (
    generate_presigned_download_url,
    list_reports_in_s3,
    upload_bytes_to_s3,
)
from app.database.activities_repo import filter_movements
from app.database.medicines_repo import list_all_medicines
from app.database.suppliers_repo import list_all_suppliers
from app.expiry_monitoring.tracker import classify_expiry
from app.stock_monitoring.monitor import get_stock_status

report_bp = Blueprint("reports", __name__)

REPORT_TYPES = {
    "stock": "Stock Inventory Report",
    "low_stock": "Low-Stock Alert Report",
    "expiry": "Expiry Risk Report (<= 60d & Expired)",
    "expired": "Expired Medicine Quarantine Report",
    "movements": "Stock Movement History Report",
    "suppliers": "Supplier Performance & Batch Report",
}


def _enrich_medicines(medicines: list[dict]) -> list[dict]:
    enriched = []
    for med in medicines:
        item = dict(med)
        item["stock_status"] = get_stock_status(med)
        item["expiry_status"] = classify_expiry(med.get("expiry_date", ""))
        item["total_value"] = round(
            int(med.get("quantity", 0)) * float(med.get("purchase_price", 0)), 2
        )
        enriched.append(item)
    return enriched


def _filter_medicine_report(
    medicines: list[dict],
    scope: str,
    start_date: str = "",
    end_date: str = "",
    category: str = "",
) -> list[dict]:
    enriched = _enrich_medicines(medicines)
    rows = []
    for item in enriched:
        if category and item.get("category", "").lower() != category.lower():
            continue
        exp = item.get("expiry_date", "")
        if scope in ("expiry", "expired") and start_date and exp < start_date:
            continue
        if scope in ("expiry", "expired") and end_date and exp > end_date:
            continue
        if scope in ("stock", "low_stock") and start_date and (item.get("created_date", "")[:10] < start_date):
            continue
        if scope in ("stock", "low_stock") and end_date and (item.get("created_date", "")[:10] > end_date):
            continue

        if scope == "low_stock" and not item["stock_status"]["is_low"]:
            continue
        if scope == "expiry" and item["expiry_status"]["code"] not in ("EXPIRED", "EXPIRING_30", "EXPIRING_60"):
            continue
        if scope == "expired" and item["expiry_status"]["code"] != "EXPIRED":
            continue
        rows.append(item)
    return rows


def _build_supplier_rows(suppliers: list[dict], medicines: list[dict]) -> list[dict]:
    enriched_meds = _enrich_medicines(medicines)
    rows = []
    for sup in suppliers:
        sid = sup["supplier_id"]
        sname = sup["supplier_name"].strip().lower()
        linked = [
            m
            for m in enriched_meds
            if m.get("supplier_id") == sid
            or (not m.get("supplier_id") and m.get("supplier", "").strip().lower() == sname)
        ]
        total_units = sum(int(m.get("quantity", 0)) for m in linked)
        total_val = round(sum(float(m.get("total_value", 0)) for m in linked), 2)
        rows.append(
            {
                **sup,
                "batch_count": len(linked),
                "total_units": total_units,
                "total_value": total_val,
            }
        )
    return rows


def _build_csv_bytes(scope: str, rows: list[dict]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)

    if scope == "movements":
        writer.writerow(
            [
                "Movement ID",
                "Date (UTC)",
                "Type",
                "Medicine Name",
                "Batch Number",
                "Previous Qty",
                "Updated Qty",
                "Change",
                "Reference No",
                "User",
                "Notes",
            ]
        )
        for r in rows:
            writer.writerow(
                [
                    r.get("movement_id", ""),
                    r.get("movement_date", ""),
                    r.get("movement_type", ""),
                    r.get("medicine_name", ""),
                    r.get("batch_number", ""),
                    r.get("previous_quantity", 0),
                    r.get("updated_quantity", 0),
                    r.get("quantity_change", 0),
                    r.get("reference_no", ""),
                    r.get("user_name", ""),
                    r.get("notes", ""),
                ]
            )
    elif scope == "suppliers":
        writer.writerow(
            [
                "Supplier ID",
                "Supplier Name",
                "Contact Person",
                "Phone",
                "Email",
                "Address",
                "Supplied Medicines",
                "Linked Batches",
                "Total Units",
                "Total Stock Value",
                "Status",
            ]
        )
        for r in rows:
            writer.writerow(
                [
                    r.get("supplier_id", ""),
                    r.get("supplier_name", ""),
                    r.get("contact_person", ""),
                    r.get("phone", ""),
                    r.get("email", ""),
                    r.get("address", ""),
                    r.get("supplied_medicines", ""),
                    r.get("batch_count", 0),
                    r.get("total_units", 0),
                    r.get("total_value", 0),
                    r.get("status", "ACTIVE"),
                ]
            )
    else:
        writer.writerow(
            [
                "Medicine ID",
                "Medicine Name",
                "Generic Name",
                "Category",
                "Manufacturer",
                "Batch Number",
                "Quantity",
                "Unit",
                "Min Stock Level",
                "Purchase Price",
                "Total Value",
                "Supplier",
                "Storage Location",
                "Manufacturing Date",
                "Expiry Date",
                "Stock Status",
                "Expiry Status",
            ]
        )
        for m in rows:
            writer.writerow(
                [
                    m.get("medicine_id", ""),
                    m.get("medicine_name", ""),
                    m.get("generic_name", ""),
                    m.get("category", ""),
                    m.get("manufacturer", ""),
                    m.get("batch_number", ""),
                    m.get("quantity", 0),
                    m.get("unit", "Units"),
                    m.get("min_stock_threshold", 0),
                    m.get("purchase_price", 0),
                    m.get("total_value", 0),
                    m.get("supplier", ""),
                    m.get("storage_location", ""),
                    m.get("manufacturing_date", ""),
                    m.get("expiry_date", ""),
                    m["stock_status"]["label"],
                    m["expiry_status"]["label"],
                ]
            )
    return buf.getvalue().encode("utf-8")


def _build_pdf_bytes(rows: list[dict], scope: str, generated_by: str) -> bytes:
    pdf = FPDF(orientation="L", unit="mm", format="A4")
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 16)
    pdf.set_text_color(13, 110, 253)
    pdf.cell(0, 10, f"MediStock - {REPORT_TYPES.get(scope, 'Inventory Report')}", new_x=XPos.LMARGIN, new_y=YPos.NEXT)

    pdf.set_font("Helvetica", "", 10)
    pdf.set_text_color(80, 80, 80)
    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    pdf.cell(
        0,
        7,
        f"Scope: {scope.upper()} | Generated: {now_str} | By: {generated_by} | Records: {len(rows)}",
        new_x=XPos.LMARGIN,
        new_y=YPos.NEXT,
    )
    pdf.ln(3)

    if scope in ("stock", "low_stock", "expiry", "expired"):
        headers = [
            ("Medicine", 50),
            ("Category", 32),
            ("Batch", 30),
            ("Supplier", 40),
            ("Qty", 18),
            ("Min", 18),
            ("Stock Status", 32),
            ("Expiry", 25),
            ("Expiry Status", 32),
        ]
        pdf.set_font("Helvetica", "B", 9)
        pdf.set_fill_color(231, 241, 255)
        pdf.set_text_color(15, 45, 90)
        for title, width in headers:
            pdf.cell(width, 8, title, border=1, fill=True)
        pdf.ln()

        pdf.set_font("Helvetica", "", 8)
        pdf.set_text_color(30, 30, 30)
        for m in rows:
            vals = [
                (str(m.get("medicine_name", ""))[:24], 50),
                (str(m.get("category", ""))[:16], 32),
                (str(m.get("batch_number", ""))[:14], 30),
                (str(m.get("supplier", ""))[:20], 40),
                (str(m.get("quantity", 0)), 18),
                (str(m.get("min_stock_threshold", 0)), 18),
                (str(m["stock_status"]["label"])[:16], 32),
                (str(m.get("expiry_date", "")), 25),
                (str(m["expiry_status"]["label"])[:16], 32),
            ]
            for val, width in vals:
                pdf.cell(width, 7, val, border=1)
            pdf.ln()
    elif scope == "movements":
        headers = [("Date", 38), ("Type", 20), ("Medicine", 55), ("Batch", 32), ("Prev->New", 32), ("User", 40), ("Notes", 60)]
        pdf.set_font("Helvetica", "B", 9)
        pdf.set_fill_color(231, 241, 255)
        for title, width in headers:
            pdf.cell(width, 8, title, border=1, fill=True)
        pdf.ln()
        pdf.set_font("Helvetica", "", 8)
        for r in rows:
            vals = [
                (str(r.get("movement_date", ""))[:19], 38),
                (str(r.get("movement_type", "")), 20),
                (str(r.get("medicine_name", ""))[:26], 55),
                (str(r.get("batch_number", ""))[:16], 32),
                (f"{r.get('previous_quantity', 0)} -> {r.get('updated_quantity', 0)}", 32),
                (str(r.get("user_name", ""))[:20], 40),
                (str(r.get("notes", ""))[:32], 60),
            ]
            for val, width in vals:
                pdf.cell(width, 7, val, border=1)
            pdf.ln()
    else:
        headers = [("Supplier", 55), ("Contact", 42), ("Phone", 35), ("Email", 55), ("Batches", 22), ("Units", 25), ("Value", 30)]
        pdf.set_font("Helvetica", "B", 9)
        pdf.set_fill_color(231, 241, 255)
        for title, width in headers:
            pdf.cell(width, 8, title, border=1, fill=True)
        pdf.ln()
        pdf.set_font("Helvetica", "", 8)
        for r in rows:
            vals = [
                (str(r.get("supplier_name", ""))[:28], 55),
                (str(r.get("contact_person", ""))[:22], 42),
                (str(r.get("phone", ""))[:18], 35),
                (str(r.get("email", ""))[:28], 55),
                (str(r.get("batch_count", 0)), 22),
                (str(r.get("total_units", 0)), 25),
                (str(r.get("total_value", 0)), 30),
            ]
            for val, width in vals:
                pdf.cell(width, 7, val, border=1)
            pdf.ln()

    output = pdf.output()
    return bytes(output) if isinstance(output, (bytearray, bytes)) else output.encode("latin-1")


def _get_report_rows(scope: str, start_date: str, end_date: str, category: str) -> list[dict]:
    if scope == "movements":
        return filter_movements(start_date=start_date, end_date=end_date, limit=500)
    medicines = list_all_medicines()
    if scope == "suppliers":
        suppliers = list_all_suppliers()
        return _build_supplier_rows(suppliers, medicines)
    return _filter_medicine_report(medicines, scope, start_date=start_date, end_date=end_date, category=category)


@report_bp.route("/reports")
@login_required
def index():
    """Reports & Analytics page with live filtering, tables, Chart.js, and CSV/PDF export."""
    scope = request.args.get("scope", "stock").strip().lower()
    if scope not in REPORT_TYPES:
        scope = "stock"
    start_date = request.args.get("start_date", "").strip()
    end_date = request.args.get("end_date", "").strip()
    category = request.args.get("category", "").strip()

    medicines = list_all_medicines()
    categories = sorted({m.get("category", "") for m in medicines if m.get("category")})
    rows = _get_report_rows(scope, start_date, end_date, category)

    # Chart.js analytics across inventory & movements
    cat_values = defaultdict(float)
    for m in _enrich_medicines(medicines):
        cat_values[m.get("category", "Other")] += m["total_value"]

    all_movements = filter_movements(start_date=start_date, end_date=end_date, limit=500)
    in_total = sum(abs(int(mv.get("quantity_change", 0))) for mv in all_movements if mv.get("movement_type") == "IN")
    out_total = sum(abs(int(mv.get("quantity_change", 0))) for mv in all_movements if mv.get("movement_type") == "OUT")

    analytics_charts = {
        "category_labels": list(cat_values.keys()),
        "category_values": [round(v, 2) for v in cat_values.values()],
        "movement_in_out": [in_total, out_total],
    }

    s3_configured = bool((current_app.config.get("S3_BUCKET_NAME") or "").strip())
    s3_reports = list_reports_in_s3() if s3_configured else []

    return render_template(
        "reports/index.html",
        report_types=REPORT_TYPES,
        scope=scope,
        rows=rows,
        categories=categories,
        analytics_charts=analytics_charts,
        s3_configured=s3_configured,
        s3_reports=s3_reports,
        filters={"start_date": start_date, "end_date": end_date, "category": category},
    )


@report_bp.route("/reports/export")
@login_required
def export_report():
    """Download filtered report as CSV or PDF (and archive privately to Amazon S3 when configured)."""
    scope = request.args.get("scope", "stock").strip().lower()
    fmt = request.args.get("format", "csv").strip().lower()
    start_date = request.args.get("start_date", "").strip()
    end_date = request.args.get("end_date", "").strip()
    category = request.args.get("category", "").strip()

    if scope not in REPORT_TYPES or fmt not in ("csv", "pdf"):
        flash("Invalid report scope or format.", "danger")
        return redirect(url_for("reports.index"))

    rows = _get_report_rows(scope, start_date, end_date, category)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    filename = f"medistock_{scope}_{timestamp}.{fmt}"

    if fmt == "csv":
        payload = _build_csv_bytes(scope, rows)
        mimetype = "text/csv; charset=utf-8"
    else:
        payload = _build_pdf_bytes(rows, scope, g.current_user["name"])
        mimetype = "application/pdf"

    if (current_app.config.get("S3_BUCKET_NAME") or "").strip():
        try:
            upload_bytes_to_s3(payload, f"reports/{filename}", mimetype)
            current_app.logger.info("Archived report to S3: reports/%s", filename)
        except Exception as exc:
            current_app.logger.warning("S3 report archive skipped: %s", exc)

    return Response(
        payload,
        mimetype=mimetype,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@report_bp.route("/reports/download")
@login_required
def download_s3_report():
    """Generate a short-lived pre-signed URL for an S3-archived inventory report."""
    s3_key = request.args.get("key", "")
    if not s3_key.startswith("reports/"):
        flash("Invalid S3 report key.", "danger")
        return redirect(url_for("reports.index"))
    url = generate_presigned_download_url(s3_key, expiration=300, download_name=s3_key.split("/")[-1])
    return redirect(url)
