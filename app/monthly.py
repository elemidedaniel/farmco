"""The month-end report: one or two pages the owner can print, save or send."""
from __future__ import annotations

import calendar
import io
from datetime import date

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
from sqlalchemy.orm import Session

from . import analysis, clock, credit, deptpnl, farm, herd as herd_svc, production, reports, suppliers
from .pricing import get_setting

GREEN = colors.HexColor("#245a37")


def n(kobo: int | None) -> str:
    """Money for the page. The standard PDF fonts have no naira sign, so amounts are written with a plain N, as people do on paper."""
    if kobo is None:
        return "-"
    v = kobo / 100
    return f"{'-' if v < 0 else ''}N{abs(v):,.0f}"


def month_bounds(month: str) -> tuple[date, date]:
    y, m = (int(x) for x in month.split("-"))
    return date(y, m, 1), date(y, m, calendar.monthrange(y, m)[1])


def build(db: Session, month: str) -> bytes:
    d1, d2 = month_bounds(month)
    d2 = min(d2, clock.local_today())
    prev_end = date.fromordinal(d1.toordinal() - 1)
    prev_start = prev_end.replace(day=1)
    ov, pnl = reports.overview(db, d1, d2), analysis.pnl(db, d1, d2)
    prev = reports.overview(db, prev_start, prev_end)
    depts = deptpnl.department_pnl(db, herd_svc.Herd(db), d1, d2)
    prods = reports.products(db, d1, d2)["best_sellers"]
    owed, payable = credit.ageing(db), suppliers.payables(db)
    attention = production.attention(db)

    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Title"], fontSize=20, textColor=GREEN, alignment=0, spaceAfter=2)
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], fontSize=12, textColor=GREEN, spaceBefore=10, spaceAfter=4, keepWithNext=1)
    small = ParagraphStyle("s", parent=ss["Normal"], fontSize=8, textColor=colors.grey)
    body = ParagraphStyle("b", parent=ss["Normal"], fontSize=9, leading=12)

    def table(rows, widths, right_from=1, bold_last=False):
        t = Table(rows, colWidths=widths, repeatRows=1)
        st = [("FONTSIZE", (0, 0), (-1, -1), 8.5), ("BACKGROUND", (0, 0), (-1, 0), GREEN), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white), ("ALIGN", (right_from, 0), (-1, -1), "RIGHT"),
              ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f3f1e8")]), ("LINEBELOW", (0, -1), (-1, -1), 0.4, colors.grey), ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]
        if bold_last:
            st.append(("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"))
        t.setStyle(TableStyle(st))
        return t

    name = get_setting(db, "business_name")
    story = [Paragraph(name, h1), Paragraph(f"Month-end report: {d1:%B %Y}" + (f" (to {d2:%d %b})" if d2 < month_bounds(month)[1] else ""), ss["Heading3"]),
             Paragraph(f"Prepared {clock.local_today():%d %b %Y}. All amounts in naira (N).", small), Spacer(1, 6)]

    change = None if not prev["revenue_kobo"] else round((ov["revenue_kobo"] - prev["revenue_kobo"]) * 100 / prev["revenue_kobo"], 1)
    story.append(Paragraph("How the month went", h2))
    story.append(table([["", "This month", "Note"],
                        ["Sales", n(ov["revenue_kobo"]), "" if change is None else f"{change:+.1f}% on {prev_start:%B}"],
                        ["Late and cancellation fees", n(pnl["late_fees_kobo"] + pnl["cancel_fees_kobo"]), ""],
                        ["Costs that belong to the month", n(pnl["expenses_kobo"]), "big purchases counted only for the days they cover"],
                        ["Cash result (money in minus costs)", n(pnl["cash_result_kobo"]), "sales on credit count when made"],
                        ["Profit on what was sold", n(pnl["margin_gross_profit_kobo"]), "" if pnl["margin_pct"] is None else f"{pnl['margin_pct']}% margin"],
                        ["Orders / average order", f"{ov['orders']} / {n(ov['avg_order_kobo'])}", ""]], [62 * mm, 40 * mm, 72 * mm], right_from=1))

    story.append(Paragraph("Who owes whom (today)", h2))
    story.append(table([["", "Total", "Overdue"], ["Customers owe the farm", n(owed["total_kobo"]), n(owed["overdue_kobo"])], ["The farm owes suppliers", n(payable["total_kobo"]), n(payable["overdue_kobo"])],
                        ["Pre-order deposits held for customers", n(reports.daily_close(db, clock.local_today())["deposits_held_total_kobo"]), ""]], [90 * mm, 42 * mm, 42 * mm]))

    story.append(Paragraph("Each department", h2))
    rows = [["Department", "Sales", "Cost of sales", "Profit", "Margin", "Spent"]]
    for r in depts["departments"]:
        if r["revenue_kobo"] or r["total_costs_kobo"]:
            rows.append([r["name"], n(r["revenue_kobo"]), n(r["cost_of_sales_kobo"]), n(r["gross_profit_kobo"]), "-" if r["margin_pct"] is None else f"{r['margin_pct']}%", n(r["total_costs_kobo"])])
    rows.append(["Whole farm", n(depts["revenue_kobo"]), n(depts["cost_of_sales_kobo"]), n(depts["gross_profit_kobo"]), "", n(depts["total_costs_kobo"])])
    story.append(table(rows, [44 * mm, 28 * mm, 28 * mm, 28 * mm, 18 * mm, 28 * mm], bold_last=True))
    if depts["unallocated_kobo"]:
        story.append(Paragraph(f"{n(depts['unallocated_kobo'])} of general costs could not be carried by any department this month (nothing was on the farm to carry it).", small))

    cats = sorted(pnl["expenses_by_category_kobo"].items(), key=lambda kv: -kv[1])[:8]
    if cats:
        story.append(Paragraph("Where the money went", h2))
        total = sum(pnl["expenses_by_category_kobo"].values()) or 1
        story.append(table([["Kind of cost", "Amount", "Share"]] + [[k.replace("_", " ").capitalize(), n(v), f"{v * 100 / total:.0f}%"] for k, v in cats], [90 * mm, 42 * mm, 42 * mm]))

    best = [p for p in prods if p["revenue_kobo"]][:8]
    if best:
        story.append(Paragraph("Best sellers", h2))
        story.append(table([["Product", "Quantity", "Sales", "Margin"]] + [[p["name"], f"{p['qty']:g} {p['unit']}", n(p["revenue_kobo"]), "-" if p["margin_pct"] is None else f"{p['margin_pct']}%"] for p in best], [70 * mm, 38 * mm, 36 * mm, 30 * mm]))

    todo = [a["message"] for a in attention][:10] + [a["message"] for a in farm.attention(db) if a["message"] not in [x["message"] for x in attention]][:0]
    if todo:
        story.append(Paragraph("Needs attention", h2))
        for t in todo:
            story.append(Paragraph("• " + t.replace("₦", "N"), body))
    story.append(Spacer(1, 8))
    story.append(Paragraph("Profit figures use the cost recorded when each item was sold. Check weights and costs on the Herd and Costs screens before relying on one month.", small))

    buf = io.BytesIO()
    SimpleDocTemplate(buf, pagesize=A4, leftMargin=16 * mm, rightMargin=16 * mm, topMargin=14 * mm, bottomMargin=14 * mm, title=f"{name} {month}").build(story)
    return buf.getvalue()
