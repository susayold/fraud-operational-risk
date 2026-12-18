import contextlib
import io
import sys
import tempfile
import unittest
from unittest.mock import patch

import openpyxl
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import validate_review_package as review
from validate_review_package import require_status_evidence


class ReviewEvidenceTests(unittest.TestCase):
    def check(self, csv, column="status", expected="PASS"):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "evidence.csv"
            path.write_text(csv, encoding="utf-8")
            errors = []
            require_status_evidence(path, column, expected, errors)
            return errors

    def test_pass_requires_rows_column_and_no_failed_checks(self):
        self.assertFalse(self.check("id,status\na,PASS\nb,PASS\n"))
        for csv in ("", "id,status\n", "id,other\na,PASS\n", "id,status\na,FAIL\n",
                    "id,status\na,\n", "id,status\na,PASS\nb,FAIL\n"):
            with self.subTest(csv=csv):
                self.assertTrue(self.check(csv))

    def test_release_must_explicitly_deny_real_organisational_approval(self):
        column = "actual_organisational_approval"
        self.assertFalse(self.check(column + "\nNO\n", column, "NO"))
        self.assertTrue(self.check(column + "\n", column, "NO"))
        self.assertTrue(self.check(column + "\nYES\n", column, "NO"))

    def test_package_entry_point_rejects_header_only_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in review.REQUIRED:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("fixture\n", encoding="utf-8")
            workbook = openpyxl.Workbook()
            for i in range(13):
                workbook.create_sheet(f"fixture{i}")
            workbook.save(root / "excel/Project5_FraudOperationalRisk_Model.xlsx")
            workbook.close()
            (root / "data_contract/source_manifest.csv").write_text(
                "dataset_id,source_url,licence_or_access_terms,canonical_path,packaged_path,downstream_use\n"
                "fixture,local,synthetic,a,b,demo\n", encoding="utf-8",
            )
            (root / "testing/release_readiness_checklist.csv").write_text(
                "actual_organisational_approval\nNO\n", encoding="utf-8")
            integrity = root / "validation/artifact_manifest_integrity.csv"
            checks = root / "validation/validation_checks.csv"
            for file in (integrity, checks):
                file.write_text("status\nPASS\n", encoding="utf-8")
            with patch.object(review, "ROOT", root), contextlib.redirect_stdout(io.StringIO()) as output:
                review.main()
                self.assertIn("VALIDATION PASS", output.getvalue())
                checks.write_text("status\n", encoding="utf-8")
                with self.assertRaises(SystemExit) as caught:
                    review.main()
                self.assertEqual(caught.exception.code, 1)
                self.assertIn("validation_checks.csv: no evidence rows", output.getvalue())
