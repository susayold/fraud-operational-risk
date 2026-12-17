"""Verify shipped aggregate checks and negative cases in isolated copies."""

import csv
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from scripts.audit_alert_aggregate_reconciliation import FILES, audit

ROOT = Path(__file__).resolve().parents[1]


def fixture(root):
    out = root / "outputs"
    out.mkdir()
    for name, _, _ in FILES.values():
        shutil.copyfile(ROOT / "outputs" / name, out / name)


def alter(root, name, key, value):
    target = root / "outputs" / name
    with target.open(newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        columns = reader.fieldnames
        rows = list(reader)
    rows[0][key] = value
    with target.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


class AggregateAudit(unittest.TestCase):
    def test_shipped_snapshot_reconciles_through_cli_without_writing(self):
        sources = [ROOT / "outputs" / name for name, _, _ in FILES.values()]
        before = [hashlib.sha256(p.read_bytes()).hexdigest() for p in sources]
        run = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts/audit_alert_aggregate_reconciliation.py")],
            cwd=ROOT, check=True, capture_output=True, text=True,
        )
        result = json.loads(run.stdout)
        self.assertEqual(result["status"], "PASS")
        self.assertEqual((result["days"], result["alert_arrivals"]), (30, 5537))
        self.assertEqual(result["handling_hours_proxy"], "1343.20")
        self.assertEqual(result["pending_dispositions"], 129)
        self.assertEqual(result["closing_backlog_count"], 0)
        self.assertEqual(result["fraud_arrival_amount_proxy"], "45917.84")
        self.assertEqual(result["positive_arrival_proxy_with_zero_eod_backlog_days"], 30)
        self.assertIn("amount actually waiting at end of day", result["unavailable"])
        self.assertFalse(result["release_approval_or_artifact_integrity_recertified"])
        self.assertEqual(before, [hashlib.sha256(p.read_bytes()).hexdigest() for p in sources])

    def test_amount_and_count_mismatches_are_not_approved(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture(root)
            alter(root, "alert_capacity_daily.csv", "total_handling_hours", "60.01")
            alter(root, "alert_outcome_summary.csv", "alerts", "12")
            result = audit(root)
            self.assertEqual(result["status"], "FAIL")
            self.assertIn("Arrivals and all dispositions differ", result["failures"])
            self.assertIn("Daily hours and count-weighted outcome hours differ", result["failures"])
            run = subprocess.run(
                [sys.executable, "-B", str(ROOT / "scripts/audit_alert_aggregate_reconciliation.py"),
                 "--root", str(root)], capture_output=True, text=True,
            )
            self.assertEqual(run.returncode, 1)

    def test_reject_duplicate_key_or_non_synthetic_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture(root)
            alter(root, "alert_capacity_daily.csv", "arrival_day", "2")
            with self.assertRaisesRegex(ValueError, "duplicate"):
                audit(root)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture(root)
            alter(root, "alert_capacity_daily.csv", "data_layer", "Observed")
            with self.assertRaisesRegex(ValueError, "data layer"):
                audit(root)

    def test_reject_nonfinite_and_check_drain_math(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture(root)
            alter(root, "alert_capacity_daily.csv", "capacity_utilisation", "NaN")
            with self.assertRaisesRegex(ValueError, "Non-finite"):
                audit(root)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fixture(root)
            alter(root, "alert_capacity_daily.csv", "end_of_day_backlog", "1")
            result = audit(root)
            self.assertIn("Day 1: end-of-day backlog does not roll forward", result["failures"])
