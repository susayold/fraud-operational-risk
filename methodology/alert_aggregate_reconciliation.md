# Read-only alert aggregate audit

Run from this project's root with Python 3.10+ (no dependencies):

    python scripts/audit_alert_aggregate_reconciliation.py

It independently checks 30 daily capacity records, aggregated case outcomes,
priority-level labels and the seven published stress scenario rows. Arrival
counts agree across the three lenses: **5,537**, with **1,343.20** proxy hours,
**0** simulated SLA breaches and **129** pending dispositions. The Base scenario
averages 184.57 arrivals per day. Counts from the summary files are not counts of
independent populations; do not add them together.

**Important column interpretation:** The archived daily CSV calls one column
`fraud_amount_waiting`. In `scripts/07_build_alert_operations.py`, it is a sum
over newly arrived, synthetic fraud-labeled alerts, not a stock of fraud
exposure in the end-of-day queue. The shipped table has a positive amount across
all 30 days even though end-of-day backlog is zero each day. Its 45,917.84 sum
is an arrival proxy only. Any amount in the backlog is not measured by this
field. Likewise, a simulated LEGITIMATE disposition need not account for every
alert with a synthetic non-fraud label.

The audit never opens row-level inputs, writes reports or changes this archived
column or published evidence. Its result is a reconciliation of these four
synthetic tables, not a new 228-check release validation, manifest review,
or confirmation of actual losses, staffing capacity, SLA or model approval.
