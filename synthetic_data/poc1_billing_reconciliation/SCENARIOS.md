# Video sample data

Only the two scenarios shown in each revised video are included.

## Billing reconciliation

Import all six CSVs in poc1_billing_reconciliation/job_data together.
Upload routing_48180.jpg and routing_48216.jpg from routing_sheets.
48180 matches across five operations and 16 hours.
48216 has a quantity difference at OP 30 (95 good plus 5 scrap against 100 good) and an hours difference at OP 60 (2 against 1.5).
Confirm the sheet values and record a reason for each decision.
After approval, expect nine lines totaling $3,256.

## Purchase order matching

Import poc2_po_matching/sales_data/sales_orders.csv.
Upload PO-9101.jpg and PO-9102.jpg from purchase_orders.
PO-9101 matches QT-2101 on three lines.
PO-9102 changes PN-27 quantity from 20 to 25 and PN-63 delivery from January 15 to January 12, 2027.
Accept both verified PO values. Expect five approved lines totaling $34,810.

The CSVs include the video-specific 1.5-hour scan and January 15 sales order date, which were originally set in temporary copies.
The four ground_truth JSON files support deterministic video extraction. The recordings simulate recognition using these values. Normal application OCR may produce additional reading exceptions.
The expected CSVs describe these four samples. expected_billing.csv marks differences as REVIEW before decisions, with approved sheet hours and amounts for the final result.
Generator scripts remain as source utilities. Running them may recreate the larger sample datasets.
See ../../docs/Application_User_Guide.html for the walkthrough.
