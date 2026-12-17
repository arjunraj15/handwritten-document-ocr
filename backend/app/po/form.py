"""The customer purchase order form (Form PO-1): where its boxes are and what they are called."""
from app.routing.layout import FormSpec

PO_FORM = FormSpec(
    name="PO-1",
    key="purchase_order",
    table_label="order lines table",
    table_columns=[
        ("line_no", "LINE"), ("part_no", "PART NO."), ("qty", "QTY"), ("unit_price", "UNIT PRICE"),
        ("requested_date", "REQUESTED DATE"),
    ],
    header_fields=[("po_no", "PO NO."), ("quote_no", "QUOTE NO."), ("po_date", "DATE"), ("terms", "TERMS")],
    footer_fields=[("notes", "NOTES / APPROVED BY|NOTES"), ("signature", "AUTHORISED SIGNATURE")],
    markers=("PURCHASE ORDER", "REQUESTED DATE", "AUTHORISED SIGNATURE", "UNIT PRICE", "QUOTE NO"),
)
