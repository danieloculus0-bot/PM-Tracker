"""Owner rule (Routing & Planning Bible C6), synthetic data only.

Overdue PM is an administrative warning. It never makes a machine unavailable, and missing PM records do
not establish failure. Only an explicit out-of-service designation or an open request marked "machine is
down" changes availability.
"""
import importlib
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def build(folder: Path):
    wb = Workbook()
    ws = wb.active
    ws.title = "Machines"
    ws.append(["Machine ID", "Machine Name", "Department", "Criticality", "Availability"])
    ws.append(["KM-1", "Synthetic Knee Mill", "Machining", "High", ""])            # badly overdue PM only
    ws.append(["LZ-1", "Synthetic Laser", "Fabrication", "High", ""])              # no PM records at all
    ws.append(["BR-1", "Synthetic Brake", "Fabrication", "High", "Out of Service"])  # explicit designation
    ws.append(["SW-1", "Synthetic Saw", "Fabrication", "Low", ""])                 # current PM, open breakdown
    tasks = wb.create_sheet("PM_Tasks")
    tasks.append(["Task ID", "Machine ID", "Task Name", "FrequencyDays", "Last Completed"])
    tasks.append(["T-KM", "KM-1", "Way lube", 30, None])
    tasks.append(["T-LZ", "LZ-1", "Lens check", 30, None])
    tasks.append(["T-BR", "BR-1", "Hydraulic check", 30, None])
    tasks.append(["T-SW", "SW-1", "Blade guard", 30, None])
    log = wb.create_sheet("Completion_Log")
    log.append(["Completion ID", "Machine ID", "Task ID", "Completed By", "Completion Date", "Completion Time",
                "Notes", "Pass/Fail"])
    wb.save(folder / "pm_data.xlsx")
    import pm_capabilities
    pm = pm_capabilities.load_app()
    saved = (pm.DB_FILE, pm.EXCEL_FILE)
    pm.DB_FILE, pm.EXCEL_FILE = folder / "pm_app.db", folder / "pm_data.xlsx"
    pm.init_db()
    con = pm.db()
    for mid, tid, when in (("KM-1", "T-KM", "2025-01-02T08:00:00"), ("BR-1", "T-BR", "2026-12-01T08:00:00"),
                           ("SW-1", "T-SW", "2026-12-01T08:00:00")):
        con.execute("INSERT INTO completions (machine_id, task_id, operator_name, completion_notes, completed_at) "
                    "VALUES (?,?,'Tech','',?)", (mid, tid, when))
    con.commit()
    con.close()
    pm.add_maintenance_request("Op", "SW-1", "", "High", "Blade broke", machine_down=True)
    pm.add_maintenance_request("Op", "KM-1", "", "High", "PM is late, please schedule")  # not a breakdown
    return saved


class PmNeverBlocksAvailability(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name)
        import pm_capabilities
        importlib.reload(pm_capabilities)
        self.cap = pm_capabilities
        self.pm = pm_capabilities.load_app()
        self.saved = build(self.folder)
        receipt = self.cap.execute({"version": 1, "operation": "equipment_status", "data_dir": str(self.folder),
                                    "as_of": "2026-12-09"})
        self.by_id = {m["machine_id"]: m["availability"] for m in receipt["machines"]}

    def tearDown(self):
        self.pm.DB_FILE, self.pm.EXCEL_FILE = self.saved
        self.tmp.cleanup()

    def test_overdue_pm_is_a_warning_and_machine_stays_available(self):
        a = self.by_id["KM-1"]
        self.assertEqual(a["state"], "available")
        self.assertEqual(a["basis"], [])
        self.assertTrue(any(w["kind"] == "pm_overdue" for w in a["pm_warnings"]))
        self.assertIs(a["pm_warnings_block"], False)

    def test_missing_pm_records_do_not_establish_failure(self):
        a = self.by_id["LZ-1"]
        self.assertEqual(a["state"], "available")
        self.assertTrue(any(w["kind"] == "pm_record_missing_or_unverified" for w in a["pm_warnings"]))

    def test_explicit_out_of_service_designation_makes_unavailable(self):
        a = self.by_id["BR-1"]
        self.assertEqual(a["state"], "unavailable")
        self.assertEqual(a["basis"][0]["kind"], "out_of_service_designation")

    def test_recorded_breakdown_makes_unavailable_and_ordinary_request_does_not(self):
        self.assertEqual(self.by_id["SW-1"]["state"], "unavailable")
        self.assertEqual(self.by_id["SW-1"]["basis"][0]["kind"], "recorded_downtime")
        self.assertEqual(self.by_id["KM-1"]["state"], "available")  # an open non-breakdown request

    def test_reservations_are_reported_as_not_recorded_not_assumed_absent(self):
        self.assertEqual(self.by_id["KM-1"]["reservations"], "not recorded by PM Tracker")

    def test_older_database_without_machine_down_column_still_reads(self):
        import sqlite3
        con = sqlite3.connect(self.folder / "pm_app.db")
        con.execute("ALTER TABLE maintenance_requests DROP COLUMN machine_down")
        con.commit()
        con.close()
        receipt = self.cap.equipment_status(str(self.folder), "2026-12-09")
        self.assertEqual({m["machine_id"]: m["availability"]["state"] for m in receipt["machines"]}["SW-1"],
                         "available")  # no breakdown flag recorded in that schema; nothing is assumed


if __name__ == "__main__":
    unittest.main()
