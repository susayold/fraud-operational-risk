"""Read-only reconciliation of the four shipped synthetic alert aggregates."""

from __future__ import annotations

import argparse
from collections import Counter
import csv
from decimal import Decimal, InvalidOperation, ROUND_CEILING
import json
from pathlib import Path


FILES = {
    "daily": ("alert_capacity_daily.csv", "Derived", ("arrival_day",)),
    "outcomes": ("alert_outcome_summary.csv", "Derived", ("review_priority", "outcome")),
    "priority": ("priority_queue_efficiency.csv", "Derived", ("review_priority",)),
    "sensitivity": ("operations_capacity_sensitivity.csv", "Proxy", ("scenario",)),
}
TOL = Decimal("0.000001")  # Published CSVs serialize floating-point estimates.


def _read(root, spec):
    name, kind, keys = spec
    with (root / "outputs" / name).open(newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        raise ValueError(f"{name}: no audit rows")
    seen = set()
    for row in rows:
        key = tuple(row.get(field) for field in keys)
        if not all(key) or key in seen:
            raise ValueError(f"{name}: missing or duplicate aggregate key {key}")
        seen.add(key)
        if row.get("data_layer") != "Synthetic" or row.get("data_status") != kind:
            raise ValueError(f"{name}: unexpected data layer or status")
    return rows


def _nm(row, key):
    try:
        n = Decimal(row[key])
    except (KeyError, TypeError, InvalidOperation) as exc:
        raise ValueError(f"Invalid numeric field: {key}") from exc
    if not n.is_finite():
        raise ValueError(f"Non-finite numeric field: {key}")
    return n


def _count(row, key):
    n = _nm(row, key)
    if n < 0 or n != n.to_integral_value():
        raise ValueError(f"Expected nonnegative integer: {key}")
    return int(n)


def _near(actual, expected):
    return abs(actual - expected) <= TOL


def audit(root):
    groups = {group: _read(Path(root), spec) for group, spec in FILES.items()}
    d, o, p, s = (groups[key] for key in ("daily", "outcomes", "priority", "sensitivity"))
    errors = []
    pass_count = 0

    def check(ok, message):
        nonlocal pass_count
        if ok:
            pass_count += 1
        else:
            errors.append(message)

    d.sort(key=lambda row: _count(row, "arrival_day"))
    days = [_count(row, "arrival_day") for row in d]
    check(all(b == a + 1 for a, b in zip(days, days[1:])),
          "Daily reporting periods must be contiguous to reconcile backlog")
    # The archived overall Base scenario uses one locked daily capacity.
    capacities = {_count(row, "capacity") for row in d}
    check(len(capacities) == 1, "Base daily capacity must be constant")
    arrivals = breaches = 0
    hours = fraud_arrival_proxy = Decimal(0)
    eod = zero_backlog_positive_proxy = 0
    for row, day in zip(d, days):
        count, cap = _count(row, "incoming_alerts"), _count(row, "capacity")
        if cap <= 0:
            raise ValueError("Daily capacity must be positive")
        handling = _nm(row, "total_handling_hours")
        sla = _count(row, "sla_breaches")
        critical = _count(row, "critical_alerts")
        check(handling >= 0 and sla <= count and critical <= count,
              f"Day {day}: invalid handling hours or counts exceed arrivals")
        check(_nm(row, "daily_surplus_deficit") == cap - count,
              f"Day {day}: surplus/deficit does not equal capacity minus arrivals")
        check(_near(_nm(row, "capacity_utilisation"), Decimal(count) / cap),
              f"Day {day}: capacity utilisation does not reconcile")
        eod = max(0, eod + count - cap)
        observed_eod = _count(row, "end_of_day_backlog")
        check(eod == observed_eod, f"Day {day}: end-of-day backlog does not roll forward")
        check(_count(row, "required_analysts_7_5h") ==
              (handling / Decimal("7.5")).to_integral_value(rounding=ROUND_CEILING),
              f"Day {day}: analyst workload proxy does not reconcile")
        proxy = _nm(row, "fraud_amount_waiting")
        check(proxy >= 0, f"Day {day}: incoming fraud amount proxy must not be negative")
        zero_backlog_positive_proxy += observed_eod == 0 and proxy > 0
        fraud_arrival_proxy += proxy
        arrivals += count
        breaches += sla
        hours += handling

    outcome_counts = Counter()
    legitimate_counts = Counter()
    outcome_sla = pending = 0
    outcome_minutes = Decimal(0)
    for row in o:
        priority, outcome = row["review_priority"], row["outcome"]
        count, sla = _count(row, "alerts"), _count(row, "sla_breaches")
        handling = _nm(row, "average_handling_minutes")
        outcome_counts[priority] += count
        outcome_sla += sla
        outcome_minutes += handling * count
        if outcome == "LEGITIMATE":
            legitimate_counts[priority] += count
        if outcome == "PENDING":
            pending += count
        check(count > 0 and 0 <= sla <= count and handling >= 0 and
              _near(_nm(row, "sla_breach_rate"), Decimal(sla) / count),
              f"{priority}/{outcome}: invalid outcome counts, minutes or SLA rate")

    check(arrivals == sum(outcome_counts.values()), "Arrivals and all dispositions differ")
    check(breaches == outcome_sla, "Daily and outcome SLA counts differ")
    check(_near(hours, outcome_minutes / 60), "Daily hours and count-weighted outcome hours differ")
    check(sum(_count(row, "critical_alerts") for row in d) == outcome_counts["CRITICAL"],
          "Daily and outcome CRITICAL counts differ")

    check({r["review_priority"] for r in p} == set(outcome_counts),
          "Priority summary and dispositions cover different priorities")
    for row in p:
        key = row["review_priority"]
        total, positive = _count(row, "alerts"), _count(row, "fraud_labels")
        negative = _count(row, "non_fraud_alerts")
        check(total > 0 and total == outcome_counts[key] and
              positive + negative == total and
              _near(_nm(row, "fraud_precision"), Decimal(positive) / total),
              f"{key}: aggregate count, label partition or precision does not reconcile")
        check(_count(row, "legitimate_outcomes") == legitimate_counts[key],
              f"{key}: legitimate disposition count differs")
    check(sum(_count(row, "alerts") for row in p) == arrivals,
          "Priority totals and daily arrivals differ")

    base = next((row for row in s if row["scenario"] == "Base"), None)
    if base is None:
        raise ValueError("Capacity scenarios omit Base")
    check(_near(_nm(base, "alerts_per_day"), Decimal(arrivals) / len(d)),
          "Base arrivals per day do not reconcile")
    check(_near(_nm(base, "estimated_handling_hours"), hours / len(d)),
          "Base handling hours per day do not reconcile")
    check(len(capacities) == 1 and _nm(base, "capacity_per_day") in capacities,
          "Base scenario capacity differs from daily capacity")
    stress_breaches = []
    for row in s:
        scenario = row["scenario"]
        alerts, capacity = _nm(row, "alerts_per_day"), _nm(row, "capacity_per_day")
        handling = _nm(row, "estimated_handling_hours")
        if capacity <= 0:
            raise ValueError("Scenario capacity must be positive")
        expect = "BREACH" if alerts > capacity else "PASS"
        check(alerts >= 0 and handling >= 0 and row["status"] == expect and
              _near(_nm(row, "capacity_utilisation"), alerts / capacity) and
              _near(_nm(row, "daily_backlog_addition"), max(0, alerts - capacity)) and
              _count(row, "required_analysts_7_5h") ==
              (handling / Decimal("7.5")).to_integral_value(rounding=ROUND_CEILING),
              f"{scenario}: invalid capacity, backlog or analyst calculation")
        if expect == "BREACH":
            stress_breaches.append(scenario)

    return {
        "status": "PASS" if not errors else "FAIL",
        "scope": "SYNTHETIC_ALERT_AGGREGATE_RECONCILIATION",
        "checks_passed": pass_count,
        "failures": errors,
        "aggregate_files": [spec[0] for spec in FILES.values()],
        "days": len(d),
        "alert_arrivals": arrivals,
        "sla_breaches": breaches,
        "pending_dispositions": pending,
        "handling_hours_proxy": str(hours.quantize(Decimal("0.01"))),
        "closing_backlog_count": _count(d[-1], "end_of_day_backlog"),
        "fraud_arrival_amount_proxy": str(fraud_arrival_proxy.quantize(Decimal("0.01"))),
        "positive_arrival_proxy_with_zero_eod_backlog_days": zero_backlog_positive_proxy,
        "stress_capacity_breaches": stress_breaches,
        "unavailable": ["amount actually waiting at end of day", "actual staffing, losses or SLA"],
        "field_interpretation": (
            "Historical fraud_amount_waiting sums synthetic fraud-labeled incoming alerts "
            "by arrival day; it is not amount in the end-of-day backlog."
        ),
        "release_approval_or_artifact_integrity_recertified": False,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args(argv)
    try:
        result = audit(args.root)
    except (OSError, ValueError, KeyError) as exc:
        parser.exit(1, f"Aggregate audit failed: {exc}\n")
    print(json.dumps(result, indent=2, allow_nan=False))
    return 0 if result["status"] == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
