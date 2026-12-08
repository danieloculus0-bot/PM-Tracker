"""Synthetic-only tests: a failed PM is never shown as done, and seeded dates are labeled as baseline."""
import io
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from pm_import import create_template


class FailedAndBaselineStatus(unittest.TestCase):
    def setUp(self):
        import pm_capabilities
        self.cap = pm_capabilities
        self.pm = pm_capabilities.load_app()
        self._tmp = tempfile.TemporaryDirectory(prefix="pm-status-")
        root = Path(self._tmp.name)
        self._saved = (self.pm.BASE_DIR, self.pm.EXCEL_FILE, self.pm.DB_FILE)
        self.pm.BASE_DIR, self.pm.EXCEL_FILE, self.pm.DB_FILE = root, root / "pm_data.xlsx", root / "pm_app.db"
        self.pm.init_db()
        self.client = self.pm.app.test_client()

    def tearDown(self):
        self.pm.BASE_DIR, self.pm.EXCEL_FILE, self.pm.DB_FILE = self._saved
        self._tmp.cleanup()

    def import_workbook(self, completions, seed=None):
        wb = create_template()
        wb["Machines"].append(["SYN-M1", "Synthetic Press", "Demo", "Test", "Synthetic Vendor"])
        wb["PM_Tasks"].append(["SYN-T1", "SYN-M1", "Synthetic monthly PM", "Synthetic", "Days", 30])
        if seed:   # the Last Completed seed column, when the template has one
            headers = [c.value for c in wb["PM_Tasks"][1]]
            if "Last Completed" not in headers:
                wb["PM_Tasks"].cell(row=1, column=len(headers) + 1, value="Last Completed")
                headers.append("Last Completed")
            wb["PM_Tasks"].cell(row=2, column=headers.index("Last Completed") + 1, value=seed)
        for i, (when, verdict) in enumerate(completions, start=1):
            wb["Completion_Log"].append([f"SYN-C{i}", "SYN-M1", "SYN-T1", "Synthetic Tech", when, "08:00", "", verdict])
        stream = io.BytesIO()
        wb.save(stream)
        wb.close()
        response = self.client.post("/import", data={"file": (io.BytesIO(stream.getvalue()), "synthetic.xlsx")})
        self.assertEqual(response.status_code, 200, response.data.decode()[:600])

    def runtime(self):
        task = next(t for t in self.pm.read_tasks() if t["task_id"] == "SYN-T1")
        return self.pm.task_runtime(task)

    def test_failed_pm_does_not_reset_the_schedule(self):
        good, bad = datetime.now() - timedelta(days=20), datetime.now() - timedelta(days=2)
        self.import_workbook([(good, "Pass"), (bad, "Fail")])
        rt = self.runtime()
        self.assertEqual((rt["status"], rt["status_label"]), ("failed", "LAST PM FAILED"))
        self.assertEqual(rt["last_completed"].date(), good.date())          # schedule runs from the passing PM
        self.assertEqual(rt["next_due"].date(), (good + timedelta(days=30)).date())
        dashboard = self.client.get("/").data.decode()
        self.assertIn("PM FAILED", dashboard)                     # machine roll-up is not CLEAR
        self.assertNotIn(">CLEAR<", dashboard)
        self.assertIn('Last PM Failed</div><div class="value">1', dashboard)
        machine = self.client.get("/machine/SYN-M1").data.decode()
        self.assertIn("LAST PM FAILED", machine)
        self.assertIn("last PM failed", machine)

    def test_a_later_completion_clears_the_failure(self):
        self.import_workbook([(datetime.now() - timedelta(days=3), "Fail")])
        self.assertEqual(self.runtime()["status"], "failed")
        self.pm.add_completion("SYN-M1", "SYN-T1", "Synthetic Tech", "repeated and passed")
        rt = self.runtime()
        self.assertNotEqual(rt["status"], "failed")
        self.assertEqual(rt["last_completed_source"], "completion")

    def test_seeded_date_schedules_but_is_labeled_baseline(self):
        seed = datetime.now() - timedelta(days=10)
        self.import_workbook([], seed=seed)
        rt = self.runtime()
        self.assertEqual(rt["last_completed_source"], "baseline_seed")
        self.assertEqual(rt["next_due"].date(), (seed + timedelta(days=30)).date())
        self.assertIn("(baseline, not a logged completion)", self.pm.last_completed_text(rt))

    def test_import_records_result_and_source(self):
        self.import_workbook([(datetime(2026, 11, 2), "Pass"), (datetime(2026, 11, 9), "Fail"),
                              (datetime(2026, 11, 16), "")])
        con = sqlite3.connect(self.pm.DB_FILE)
        rows = con.execute("SELECT date(completed_at), result, source FROM completions ORDER BY completed_at").fetchall()
        con.close()
        self.assertEqual(rows, [("2026-11-02", "pass", "import"), ("2026-11-09", "fail", "import"),
                                ("2026-11-16", None, "import")])

    def test_capability_report_uses_the_stored_result(self):
        self.import_workbook([(datetime.now() - timedelta(days=2), "Fail")])
        status = self.cap.execute({"version": 1, "operation": "equipment_status",
                                   "data_dir": str(self.pm.BASE_DIR)})
        task = status["machines"][0]["tasks"][0]
        self.assertEqual((task["evidence"], task["record_source"]), ("failed_completion", "import"))


class LegacyDatabaseMigration(unittest.TestCase):
    def test_old_database_gains_columns_without_losing_rows_and_twice_is_harmless(self):
        import pm_capabilities
        pm = pm_capabilities.load_app()
        with tempfile.TemporaryDirectory(prefix="pm-migrate-") as d:
            saved = pm.DB_FILE
            pm.DB_FILE = Path(d) / "pm_app.db"
            try:
                con = sqlite3.connect(pm.DB_FILE)
                con.execute("CREATE TABLE completions (id INTEGER PRIMARY KEY AUTOINCREMENT, machine_id TEXT NOT NULL, "
                            "task_id TEXT NOT NULL, operator_name TEXT NOT NULL, completion_notes TEXT, "
                            "completed_at TEXT NOT NULL)")
                con.execute("INSERT INTO completions (machine_id, task_id, operator_name, completed_at) "
                            "VALUES ('SYN-M1','SYN-T1','Synthetic Tech','2026-10-01T08:00:00')")
                con.commit()
                con.close()
                pm.init_db()
                pm.init_db()
                con = sqlite3.connect(pm.DB_FILE)
                cols = [r[1] for r in con.execute("PRAGMA table_info(completions)")]
                rows = con.execute("SELECT machine_id, result, source FROM completions").fetchall()
                con.close()
                self.assertEqual(cols[-2:], ["result", "source"])
                self.assertEqual(rows, [("SYN-M1", None, None)])
            finally:
                pm.DB_FILE = saved


if __name__ == "__main__":
    unittest.main()
