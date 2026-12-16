"""Rechnungs-PDF-Rendering via WeasyPrint."""

from __future__ import annotations

from io import BytesIO
from html import escape

from weasyprint import HTML

from app.models.invoice import Invoice
from app.models.organization import Organization


def _format_money(value: float, currency: str) -> str:
    return f"{value:,.2f} {currency}".replace(",", "X").replace(".", ",").replace("X", ".")


def render_invoice_pdf(invoice: Invoice, org: Organization) -> bytes:
    """Erzeugt eine PDF-Rechnung als Bytes."""
    invoice_no = f"NX-{invoice.period_start.year}-{invoice.id:05d}"
    period_start = invoice.period_start.strftime("%d.%m.%Y")
    # period_end ist exklusiv → fuer Anzeige -1 Tag
    from datetime import timedelta
    end_display = (invoice.period_end - timedelta(seconds=1)).strftime("%d.%m.%Y")
    issued_at = (invoice.issued_at or invoice.created_at).strftime("%d.%m.%Y") if (invoice.issued_at or invoice.created_at) else ""

    rows = "".join(
        f"""
        <tr>
            <td>{escape(line.description)}</td>
            <td class="num">{line.quantity:.2f}</td>
            <td>{escape(line.unit)}</td>
            <td class="num">{_format_money(line.unit_price, invoice.currency)}</td>
            <td class="num">{_format_money(line.amount, invoice.currency)}</td>
        </tr>
        """
        for line in invoice.lines
    )

    html = f"""<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<title>Rechnung {invoice_no}</title>
<style>
@page {{
    size: A4;
    margin: 22mm 18mm 22mm 18mm;
}}
body {{
    font-family: 'DejaVu Sans', sans-serif;
    color: #1a1a1a;
    font-size: 11pt;
    line-height: 1.45;
}}
.header {{
    display: flex;
    justify-content: space-between;
    align-items: flex-start;
    border-bottom: 2px solid #222;
    padding-bottom: 10mm;
    margin-bottom: 10mm;
}}
.brand h1 {{
    margin: 0;
    font-size: 22pt;
    font-weight: 700;
    letter-spacing: -0.5px;
}}
.brand .tag {{
    color: #666;
    font-size: 10pt;
    margin-top: 2mm;
}}
.meta {{
    text-align: right;
    font-size: 10pt;
}}
.meta .label {{
    color: #666;
}}
.meta .value {{
    font-weight: 600;
}}
h2 {{
    font-size: 13pt;
    margin: 8mm 0 3mm 0;
    border-bottom: 1px solid #ddd;
    padding-bottom: 1mm;
}}
table.lines {{
    width: 100%;
    border-collapse: collapse;
    margin-top: 4mm;
}}
table.lines th {{
    text-align: left;
    border-bottom: 2px solid #222;
    padding: 2mm 2mm;
    font-size: 10pt;
    text-transform: uppercase;
    letter-spacing: 0.5px;
    color: #444;
}}
table.lines td {{
    border-bottom: 1px solid #eee;
    padding: 2.5mm 2mm;
    font-size: 11pt;
}}
table.lines td.num,
table.lines th.num {{
    text-align: right;
    font-variant-numeric: tabular-nums;
}}
.totals {{
    margin-top: 6mm;
    margin-left: auto;
    width: 80mm;
    font-size: 11pt;
}}
.totals .row {{
    display: flex;
    justify-content: space-between;
    padding: 1.5mm 0;
}}
.totals .row.sep {{
    border-top: 1px solid #ddd;
    margin-top: 2mm;
    padding-top: 3mm;
}}
.totals .row.total {{
    border-top: 2px solid #222;
    margin-top: 2mm;
    padding-top: 3mm;
    font-size: 13pt;
    font-weight: 700;
}}
.footer {{
    margin-top: 14mm;
    padding-top: 6mm;
    border-top: 1px solid #ddd;
    font-size: 9pt;
    color: #777;
    text-align: center;
}}
.muted {{
    color: #666;
    font-size: 10pt;
}}
</style>
</head>
<body>

<div class="header">
    <div class="brand">
        <h1>NexusPanel</h1>
        <div class="tag">Game-Server-Hosting</div>
    </div>
    <div class="meta">
        <div><span class="label">Rechnung</span> &nbsp; <span class="value">{escape(invoice_no)}</span></div>
        <div><span class="label">Datum</span> &nbsp; <span class="value">{issued_at}</span></div>
        <div><span class="label">Status</span> &nbsp; <span class="value">{escape(invoice.status)}</span></div>
    </div>
</div>

<div>
    <h2>Empfaenger</h2>
    <div><strong>{escape(org.name)}</strong></div>
    <div class="muted">Org-ID: {org.id}</div>
</div>

<div>
    <h2>Abrechnungszeitraum</h2>
    <div>{period_start} &ndash; {end_display}</div>
</div>

<h2>Positionen</h2>
<table class="lines">
    <thead>
        <tr>
            <th>Beschreibung</th>
            <th class="num">Menge</th>
            <th>Einheit</th>
            <th class="num">Einzelpreis</th>
            <th class="num">Betrag</th>
        </tr>
    </thead>
    <tbody>
        {rows}
    </tbody>
</table>

<div class="totals">
    <div class="row"><span>Zwischensumme</span><span>{_format_money(invoice.subtotal, invoice.currency)}</span></div>
    <div class="row"><span>Rabatt ({invoice.discount_percent:.1f} %)</span><span>&minus; {_format_money(invoice.discount_amount, invoice.currency)}</span></div>
    <div class="row sep"><span>Netto</span><span>{_format_money(invoice.net_amount, invoice.currency)}</span></div>
    <div class="row"><span>USt ({invoice.vat_percent:.1f} %)</span><span>{_format_money(invoice.vat_amount, invoice.currency)}</span></div>
    <div class="row total"><span>Gesamt</span><span>{_format_money(invoice.total, invoice.currency)}</span></div>
</div>

<div class="footer">
    Automatisch erzeugt durch NexusPanel &middot; Beleg-Nr. {escape(invoice_no)}
</div>

</body>
</html>"""

    buffer = BytesIO()
    HTML(string=html).write_pdf(target=buffer)
    return buffer.getvalue()
