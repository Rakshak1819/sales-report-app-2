# app.py
# Streamlit Report Generator (CSV/Excel)
# - Password gate via Streamlit Cloud Secrets (APP_PASSWORD)
# - Auto-detect date column (user can override)
# - User can uncheck ANY output column (including the date column)
# - Filters: Date range + Type == "Sale Created"
# - Output:
#     CSV: includes Store row + TOTAL row + data rows
#     PDF: header already shows Store/Item/DateRange, so PDF TABLE omits Store row
#          and starts with TOTAL row + data rows
# - Download filename = OriginalFileName_YYYY-MM-DD-YYYY-MM-DD.(csv|pdf)
# - PDF enhancements:
#     * Bigger font for TOTAL row (top row of PDF table)
#     * Automatic column width control (content-based) + scaling to fit page width

from __future__ import annotations

from datetime import datetime, time
from typing import List
import io

import pandas as pd
import streamlit as st

# PDF (ReportLab)
from reportlab.lib.pagesizes import A4
from reportlab.lib import colors
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
from reportlab.pdfbase import pdfmetrics


# ---------------- Password Gate ----------------
# (Won't error locally if secrets.toml doesn't exist)

APP_PASSWORD = ""
try:
    APP_PASSWORD = st.secrets["APP_PASSWORD"]
except Exception:
    APP_PASSWORD = ""

if APP_PASSWORD:
    if "authenticated" not in st.session_state:
        st.session_state.authenticated = False

    if not st.session_state.authenticated:
        st.title("Login")
        pwd = st.text_input("Password", type="password")
        if pwd == APP_PASSWORD:
            st.session_state.authenticated = True
            st.rerun()
        elif pwd:
            st.error("Incorrect password")
        st.stop()


# ---------------- Helpers ----------------

def store_display(store: str) -> str:
    s = (store or "").strip().upper()
    if s == "OL":
        return "Oakridge Liquors"
    if s == "LB":
        return "Liquor Barn"
    return ""


def detect_date_candidates(cols: List[str]) -> List[str]:
    ranked = []
    for c in cols:
        cl = c.lower()
        score = 0
        if cl in {"date", "datetime", "timestamp", "time", "dt"}:
            score += 10
        if "date" in cl:
            score += 5
        if "time" in cl:
            score += 3
        ranked.append((score, c))
    ranked.sort(reverse=True)
    return [c for _, c in ranked]


def auto_pick_date_col(df: pd.DataFrame, cols: List[str]) -> str:
    candidates = detect_date_candidates(cols)
    best_col = candidates[0] if candidates else cols[0]
    best_count = -1
    for c in candidates[:10]:
        parsed = pd.to_datetime(df[c], errors="coerce")
        cnt = int(parsed.notna().sum())
        if cnt > best_count:
            best_count = cnt
            best_col = c
    return best_col


def consistent_preview(df: pd.DataFrame, max_rows: int = 14) -> pd.DataFrame:
    if df.empty or len(df) <= max_rows:
        return df
    head_n = max_rows // 2
    tail_n = max_rows - head_n
    sep = pd.DataFrame([["..."] * df.shape[1]], columns=df.columns)
    return pd.concat([df.head(head_n), sep, df.tail(tail_n)], ignore_index=True)


def build_store_row(cols: List[str], store_text: str, item_value: str, date_range_text: str) -> pd.DataFrame:
    """
    Store row (CSV only):
    - Store label ALWAYS in first selected column
    - Item and Date Range into their columns if present; else appended to first column
    """
    row = {c: "" for c in cols}
    first = cols[0]
    row[first] = (store_text or "").strip()

    if "Item" in row:
        row["Item"] = (item_value or "").strip()
    else:
        if item_value:
            row[first] = f"{row[first]} | Item: {(item_value or '').strip()}".strip(" |")

    if "Date Range" in row:
        row["Date Range"] = date_range_text
    else:
        if date_range_text:
            row[first] = f"{row[first]} | Range: {date_range_text}".strip(" |")

    return pd.DataFrame([row], columns=cols)


def build_total_row(cols: List[str], total_amount: float) -> pd.DataFrame:
    row = {c: "" for c in cols}
    first = cols[0]
    row[first] = "TOTAL"

    if "Amount" in row:
        row["Amount"] = float(total_amount)
    else:
        row[first] = f"TOTAL | Amount: {total_amount:.2f}"

    return pd.DataFrame([row], columns=cols)


def _estimate_col_widths(data: List[List[str]], font_name: str, font_size: int, padding_pts: int = 14) -> List[float]:
    """Estimate each column width (points) based on maximum string width per column + padding."""
    n_cols = len(data[0]) if data else 0
    widths = [0.0] * n_cols

    for row in data:
        for j, cell in enumerate(row):
            s = "" if cell is None else str(cell)
            w = pdfmetrics.stringWidth(s, font_name, font_size)
            if w > widths[j]:
                widths[j] = w

    return [w + padding_pts for w in widths]


def dataframe_to_pdf(df: pd.DataFrame, title: str, top_rows_count: int = 1) -> io.BytesIO:
    """
    PDF:
    - Title at top (store | item | date range)
    - Table with header row repeating
    - Bigger font for top_rows_count rows after header (for PDF we use 1 = TOTAL row)
    - Automatic column widths based on content, scaled to fit page width
    """
    buffer = io.BytesIO()

    base_font = "Helvetica"
    base_font_bold = "Helvetica-Bold"

    page_w, _ = A4
    left_margin = 24
    right_margin = 24
    top_margin = 24
    bottom_margin = 24
    usable_w = page_w - left_margin - right_margin

    doc = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        leftMargin=left_margin,
        rightMargin=right_margin,
        topMargin=top_margin,
        bottomMargin=bottom_margin,
    )

    styles = getSampleStyleSheet()
    story = []
    story.append(Paragraph(title, styles["Title"]))
    story.append(Spacer(1, 8))

    header = [str(c) for c in df.columns.tolist()]
    body = df.astype(str).fillna("").values.tolist()
    data = [header] + body

    base_font_size = 8
    col_widths = _estimate_col_widths(data, base_font, base_font_size, padding_pts=14)

    total_w = sum(col_widths)
    if total_w > usable_w and total_w > 0:
        scale = usable_w / total_w
        col_widths = [w * scale for w in col_widths]

    table = Table(data, colWidths=col_widths, repeatRows=1)

    # Rows: 0=header, 1=first body row (TOTAL row in our PDF df)
    top_end_row = min(len(data) - 1, top_rows_count)  # style rows 1..top_rows_count

    style_cmds = [
        ("GRID", (0, 0), (-1, -1), 0.25, colors.black),
        ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
        ("FONTNAME", (0, 0), (-1, 0), base_font_bold),
        ("FONTSIZE", (0, 0), (-1, 0), 10),
        ("ALIGN", (0, 0), (-1, 0), "CENTER"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("FONTNAME", (0, 1), (-1, -1), base_font),
        ("FONTSIZE", (0, 1), (-1, -1), base_font_size),
    ]

    # Bigger font + subtle background for TOTAL row (row 1)
    if top_end_row >= 1:
        style_cmds += [
            ("FONTNAME", (0, 1), (-1, top_end_row), base_font_bold),
            ("FONTSIZE", (0, 1), (-1, top_end_row), 11),
            ("BACKGROUND", (0, 1), (-1, top_end_row), colors.whitesmoke),
        ]

    table.setStyle(TableStyle(style_cmds))
    story.append(table)

    doc.build(story)
    buffer.seek(0)
    return buffer


# ---------------- App ----------------

st.set_page_config(page_title="Sales Filter Report", layout="wide")
st.title("Sales Filter Report")

uploaded = st.file_uploader("Upload CSV or Excel", type=["csv", "xlsx", "xls"])
if not uploaded:
    st.stop()

# Read file
try:
    if uploaded.name.lower().endswith(".csv"):
        df = pd.read_csv(uploaded)
    else:
        df = pd.read_excel(uploaded, engine="openpyxl")
except Exception as e:
    st.error(f"Could not read file: {e}")
    st.stop()

if "Qty On Hand" in df.columns:
    df = df.rename(columns={"Qty On Hand": "Quantity"})

# Required columns
for col in ["Type", "Item", "Amount"]:
    if col not in df.columns:
        st.error(f"Missing required column: {col}")
        st.stop()

cols = df.columns.tolist()

# Sidebar inputs
st.sidebar.header("Inputs")
store_in = st.sidebar.text_input("Store (OL/LB)", value="OL")
store_text = store_display(store_in)

# Date column (auto detect)
auto_date_col = auto_pick_date_col(df, cols)
date_col = st.sidebar.selectbox(
    "Date column (auto-detected)",
    options=[auto_date_col] + [c for c in cols if c != auto_date_col],
)

# Parse dates and bounds
df["_date_parsed"] = pd.to_datetime(df[date_col], errors="coerce")
valid_dates = df["_date_parsed"].dropna()
if valid_dates.empty:
    st.error("No valid dates found in the selected date column.")
    st.stop()

start_date = st.sidebar.date_input("Start date", valid_dates.min().date())
end_date = st.sidebar.date_input("End date", valid_dates.max().date())

# Columns checklist (+ output-only "Date Range")
output_extra_cols = ["Date Range"] if "Date Range" not in cols else []
all_cols = cols + output_extra_cols

st.sidebar.markdown("**Columns to include**")

# Initialize/refresh state if columns changed
if "col_state" not in st.session_state or set(st.session_state.col_state.keys()) != set(all_cols):
    st.session_state.col_state = {c: True for c in all_cols}

# Select all / none
b1, b2 = st.sidebar.columns(2)
if b1.button("Select all"):
    for c in all_cols:
        st.session_state.col_state[c] = True
if b2.button("Select none"):
    for c in all_cols:
        st.session_state.col_state[c] = False

for c in all_cols:
    st.session_state.col_state[c] = st.sidebar.checkbox(c, value=st.session_state.col_state[c], key=f"col_{c}")

selected_cols = [c for c in all_cols if st.session_state.col_state[c]]
if not selected_cols:
    st.sidebar.error("Select at least one column.")
    st.stop()

# Filtering
start_dt = datetime.combine(start_date, time.min)
end_dt = datetime.combine(end_date, time.max)

filtered = df[
    (df["_date_parsed"].notna())
    & (df["_date_parsed"] >= start_dt)
    & (df["_date_parsed"] <= end_dt)
    & (df["Type"].astype(str).str.strip() == "Sale Created")
].copy()

total_amount = float(pd.to_numeric(filtered["Amount"], errors="coerce").fillna(0).sum())
item_value = str(filtered["Item"].iloc[0]).strip() if not filtered.empty else ""

# Date range text shown inside file (YYYY/MM/DD-YYYY/MM/DD)
date_range_text = f"{start_dt.strftime('%Y/%m/%d')}-{end_dt.strftime('%Y/%m/%d')}"

# Build output body (user may uncheck the date column; fine)
body = filtered.copy()
if "Date Range" in selected_cols and "Date Range" not in body.columns:
    body["Date Range"] = ""

body = body[[c for c in selected_cols if (c in body.columns) or (c == "Date Range")]]

# Rows
store_row = build_store_row(body.columns.tolist(), store_text, item_value, date_range_text)
total_row = build_total_row(body.columns.tolist(), total_amount)

# CSV output includes Store row
out_df_csv = pd.concat([store_row, total_row, body], ignore_index=True)

# PDF output omits Store row (header already includes Store/Item/DateRange)
out_df_pdf = pd.concat([total_row, body], ignore_index=True)

# Filenames (original uploaded name + date range)
base_name = uploaded.name.rsplit(".", 1)[0]
file_range_for_name = f"{start_dt.strftime('%Y-%m-%d')}-{end_dt.strftime('%Y-%m-%d')}"
csv_name = f"{base_name}_{file_range_for_name}.csv"
pdf_name = f"{base_name}_{file_range_for_name}.pdf"

# UI
left, right = st.columns([3, 1])

with left:
    st.dataframe(consistent_preview(out_df_csv), use_container_width=True, height=520)

with right:
    st.metric("Filtered rows", len(filtered))
    st.metric("Total Amount", f"{total_amount:.2f}")

    # CSV download
    st.download_button(
        "Download CSV",
        data=out_df_csv.to_csv(index=False).encode("utf-8"),
        file_name=csv_name,
        mime="text/csv",
    )

    # PDF download
    pdf_title = f"{store_text} | {item_value} | {date_range_text}".strip(" |")
    pdf_buffer = dataframe_to_pdf(out_df_pdf, title=pdf_title, top_rows_count=1)

    st.download_button(
        "Download PDF",
        data=pdf_buffer,
        file_name=pdf_name,
        mime="application/pdf",
    )
