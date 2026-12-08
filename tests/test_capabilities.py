"""Synthetic-only tests for the axiom-capability/1 manifest: evidence classes are kept apart."""
import hashlib
import importlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def build_site(folder: Path):
    """Four synthetic machines, one task each, one per evidence class."""
    wb = Workbook()
    ws = wb.active
    ws.title = "Machines"
    ws.append(["Machine ID", "Machine Name", "Department", "Criticality"])
    for mid, name in (("LZR-1", "Synthetic Laser"), ("DRL-1", "Synthetic Drill"),
                      ("TAP-1", "Synthetic Tapper"), ("SAW-1", "Synthetic Saw")):
        ws.append([mid, name, "Fabrication", "High"])
    tasks = wb.create_sheet("PM_Tasks")
    tasks.append(["Task ID", "Machine ID", "Task Name", "FrequencyDays", "Last Completed"])
    tasks.append(["T-LZR", "LZR-1", "Lens check", 30, None])
    tasks.append(["T-DRL", "DRL-1", "Spindle lube", 30, "2026-11-20"])   # seed only
    tasks.append(["T-TAP", "TAP-1", "Torque clutch", 30, None])
    tasks.append(["T-SAW", "SAW-1", "Blade guard", 30, None])           # nothing at all
    tasks.append(["T-SAW2", "SAW-1", "Coolant", 30, None])              # imported with a blank result
    log = wb.create_sheet("Completion_Log")
    log.append(["Completion ID", "Machine ID", "Task ID", "Completed By", "Completion Date", "Completion Time",
                "Notes", "Pass/Fail"])
    log.append(["C1", "LZR-1", "T-LZR", "Tech A", datetime(2026, 11, 25), None, "", "Pass"])
    log.append(["C2", "TAP-1", "T-TAP", "Tech B", datetime(2026, 11, 26), None, "clutch slips", "Fail"])
    log.append(["C3", "SAW-1", "T-SAW2", "Tech C", datetime(2026, 11, 27), None, "", None])
    wb.save(folder / "pm_data.xlsx")
    import pm_capabilities
    pm = pm_capabilities.load_app()
    saved = (pm.DB_FILE, pm.EXCEL_FILE)
    pm.DB_FILE, pm.EXCEL_FILE = folder / "pm_app.db", folder / "pm_data.xlsx"
    pm.init_db()
    con = pm.db()
    con.execute("INSERT INTO completions (machine_id, task_id, operator_name, completion_notes, completed_at) "
                "VALUES ('LZR-1','T-LZR','Tech A','', '2026-11-25T08:00:00')")
    con.execute("INSERT INTO completions (machine_id, task_id, operator_name, completion_notes, completed_at) "
                "VALUES ('TAP-1','T-TAP','Tech B','clutch slips', '2026-11-26T09:00:00')")
    con.execute("INSERT INTO completions (machine_id, task_id, operator_name, completion_notes, completed_at) "
                "VALUES ('SAW-1','T-SAW2','Tech C','', '2026-11-27T10:00:00')")
    con.execute("INSERT INTO maintenance_requests (request_number, submitted_by, submitted_at, machine_id, priority, "
                "description, status) VALUES ('MR-1','Op','2026-12-01T07:00:00','TAP-1','High','Clutch slipping','Open')")
    con.commit()
    con.close()
    return saved


class EquipmentStatus(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory(prefix="pm-cap-")
        self.dir = Path(self._tmp.name)
        self._saved = build_site(self.dir)
        import pm_capabilities
        self.cap = pm_capabilities

    def tearDown(self):
        pm = self.cap.load_app()
        pm.DB_FILE, pm.EXCEL_FILE = self._saved   # the web app's own paths, untouched for other tests
        self._tmp.cleanup()

    def status(self):
        return {m["machine_id"]: m for m in self.cap.execute(
            {"version": 1, "operation": "equipment_status", "data_dir": str(self.dir), "as_of": "2026-12-08"})["machines"]}

    def test_manifest_contract(self):
        m = self.cap.manifest()
        self.assertEqual(m["contract"], "axiom-capability/1")
        self.assertEqual([o["effect"] for o in m["operations"]], ["read"])

    def test_evidence_classes_are_kept_apart(self):
        s = self.status()
        self.assertEqual(s["LZR-1"]["tasks"][0]["evidence"], "verified_completion")
        self.assertEqual(s["LZR-1"]["tasks"][0]["verified_status"], "current")
        self.assertEqual(s["DRL-1"]["tasks"][0]["evidence"], "baseline_seed")
        self.assertEqual(s["DRL-1"]["tasks"][0]["verified_status"], "unverified")
        self.assertEqual(s["TAP-1"]["tasks"][0]["evidence"], "failed_completion")
        self.assertEqual(s["TAP-1"]["tasks"][0]["verified_status"], "unverified")
        self.assertEqual(s["SAW-1"]["tasks"][0]["evidence"], "none")
        self.assertEqual(s["SAW-1"]["tasks"][1]["evidence"], "unconfirmed_result")
        self.assertEqual(s["SAW-1"]["tasks"][1]["verified_status"], "unverified")
        self.assertEqual([r["request_number"] for r in s["TAP-1"]["open_requests"]], ["MR-1"])

    def test_dashboard_and_report_disagree_where_documented(self):
        """Rows written before the result column existed carry no result, so the dashboard cannot know the
        PM failed; this report still finds the Fail in the workbook log."""
        pm = self.cap.load_app()
        tasks = pm.read_tasks()
        tap = pm.task_runtime(next(t for t in tasks if t["machine_id"] == "TAP-1"))
        self.assertIsNotNone(tap["next_due"])                  # dashboard: scheduled from the failed completion
        self.assertIsNone(self.status()["TAP-1"]["tasks"][0]["verified_next_due"])

    def test_read_only(self):
        before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.dir.iterdir()}
        self.status()
        after = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in self.dir.iterdir()}
        self.assertEqual(before, after)

    def test_rejects_bad_envelope(self):
        for bad in ({"version": 1, "operation": "equipment_status"},
                    {"version": 1, "operation": "complete_task", "data_dir": str(self.dir)},
                    {"version": 1, "operation": "equipment_status", "data_dir": str(self.dir), "extra": 1}):
            with self.assertRaises(ValueError):
                self.cap.execute(bad)

    def test_never_imports_another_programs_app_module(self):
        """EZ-FEA (and others) ship a top-level app.py; the manifest must load PM Tracker's own."""
        fake = Path(self._tmp.name) / "decoy"
        fake.mkdir()
        (fake / "app.py").write_text("raise ImportError('wrong app.py imported')\n")
        sys.path.insert(0, str(fake))
        sys.modules.pop("app", None)
        try:
            self.assertTrue(self.status())
        finally:
            sys.path.remove(str(fake))

    def test_cli_transport(self):
        out = subprocess.run([sys.executable, "-m", "pm_capabilities"], cwd=ROOT, capture_output=True, text=True,
                             input=json.dumps({"version": 1, "operation": "equipment_status",
                                               "data_dir": str(self.dir), "as_of": "2026-12-08"}))
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertTrue(json.loads(out.stdout)["ok"])


if __name__ == "__main__":
    unittest.main()
