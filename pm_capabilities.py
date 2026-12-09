"""PM Tracker capability contract (axiom-capability/1): read the existing records, never write.

One read operation, ``equipment_status``, reports each machine's preventive-maintenance
standing from the site's own ``pm_data.xlsx`` and ``pm_app.db`` using the same functions
the web app uses (``read_machines``, ``read_tasks``, ``latest_completion``), plus open
maintenance requests. It adds the one thing the dashboard does not show: **what kind of
evidence stands behind each "last completed" date**.

Evidence classes, per task:
- ``verified_completion``: a completion row in ``pm_app.db`` with an operator name, whose matching
  ``Completion_Log`` row (if any) says Pass.
- ``unconfirmed_result``: a completion row with no operator name, or whose matching log row has a
  blank or unrecognized Pass/Fail.
- ``failed_completion``: the matching ``Completion_Log`` row says Fail. The dashboard still
  counts it as done (Pass/Fail is not stored in the database); this report does not.
- ``baseline_seed``: only the workbook's ``Last Completed``/``Next Due`` seed columns. An
  administrative starting value, not a record that the work was done.
- ``none``: nothing.

Known limits stated in every receipt: completions recorded before the ``result``/``source``
columns existed cannot be told apart as app-entered or imported; completion rows carry no
verifier other than the operator name.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
from datetime import date, datetime
from pathlib import Path

_MANIFEST = {
    "contract": "axiom-capability/1",
    "program": {"id": "pm-tracker", "name": "PM Tracker", "version": "0.1.0"},
    "transports": [
        {"kind": "python", "call": "pm_capabilities.execute(request)"},
        {"kind": "cli", "command": "python -m pm_capabilities", "stdin": "request JSON",
         "stdout": "receipt JSON with ok; exit 0 success, 2 error"},
        {"kind": "cli", "command": "python -m pm_capabilities --capabilities", "stdout": "this manifest"},
    ],
    "request_envelope": {"version": 1, "operation": "<id>", "data_dir": "folder holding pm_data.xlsx and pm_app.db",
                         "as_of": "YYYY-MM-DD (optional, defaults to today)"},
    "effects": {"read": "Reads the site's workbook and database; writes nothing"},
    "operations": [{
        "id": "equipment_status",
        "summary": "Per-machine PM standing with the evidence class behind each completion date, and open requests",
        "category": "maintenance",
        "effect": "read",
        "inputs": {"data_dir": "existing folder", "as_of": "optional ISO date"},
        "receipt": ["as_of", "source_sha256", "machines", "limitations"],
        "availability_rule": "machines[].availability.state comes only from explicit out-of-service designations "
                             "and open requests marked machine down; PM warnings never change it",
        "status": "experimental",
        "requires": "A PM Tracker data folder; synthetic data only in public tests",
    }],
}

LIMITATIONS = ("Completions recorded before the result/source columns existed cannot be told apart as app-entered "
               "or imported; for those, Pass/Fail is read from the workbook Completion_Log where a matching row "
               "exists. Completion rows name an operator but carry no independent verifier.")


def manifest() -> dict:
    return json.loads(json.dumps(_MANIFEST))


def _digest(path: Path) -> str | None:
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None


def _log_results(workbook_path: Path) -> dict:
    """(machine, task, date) -> 'pass' | 'fail' | 'blank' from the workbook Completion_Log.

    Matched by calendar date; two results for one task on one day resolve to the last row.
    """""
    from openpyxl import load_workbook
    out = {}
    wb = load_workbook(workbook_path, data_only=True, read_only=True)
    try:
        if "Completion_Log" not in wb.sheetnames:
            return out
        rows = wb["Completion_Log"].iter_rows(values_only=True)
        header = [str(h or "").strip().lower() for h in next(rows, [])]
        idx = {h: i for i, h in enumerate(header)}
        need = ("machine id", "task id", "completion date", "pass/fail")
        if any(k not in idx for k in need):
            return out
        for r in rows:
            machine, task = str(r[idx["machine id"]] or "").strip(), str(r[idx["task id"]] or "").strip()
            when, verdict = r[idx["completion date"]], str(r[idx["pass/fail"]] or "").strip().lower()
            if not machine or not task or when in (None, ""):
                continue
            day = when.date() if isinstance(when, datetime) else when if isinstance(when, date) else \
                datetime.fromisoformat(str(when)[:10]).date()
            out[(machine, task, day.isoformat())] = verdict if verdict in ("pass", "fail") else "blank"
    finally:
        wb.close()
    return out


def load_app():
    """PM Tracker's own ``app.py``, loaded by path under a unique name.

    ``import app`` is ambiguous once other programs share the interpreter (EZ-FEA also ships a
    top-level ``app.py``), so the manifest never imports it by that name.
    """
    import importlib.util
    name = "pm_tracker_app"
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / "app.py")
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            sys.modules.pop(name, None)
            raise
    return sys.modules[name]


class _bound:
    """Use the web app's own readers against one data folder, then restore its paths."""
    def __init__(self, data_dir: Path):
        self.dir = data_dir

    def __enter__(self):
        pm = load_app()
        self.pm, self.saved = pm, (pm.EXCEL_FILE, pm.DB_FILE)
        pm.EXCEL_FILE, pm.DB_FILE = self.dir / "pm_data.xlsx", self.dir / "pm_app.db"
        return pm

    def __exit__(self, *exc):
        self.pm.EXCEL_FILE, self.pm.DB_FILE = self.saved


def equipment_status(data_dir: str, as_of: str | None = None) -> dict:
    folder = Path(data_dir)
    if not (folder / "pm_data.xlsx").is_file():
        raise ValueError("data_dir must contain pm_data.xlsx")
    day = date.fromisoformat(as_of) if as_of else date.today()
    before = (_digest(folder / "pm_data.xlsx"), _digest(folder / "pm_app.db"))
    if not (folder / "pm_app.db").is_file():
        raise ValueError("data_dir must contain pm_app.db (PM Tracker has not been initialized there)")
    with _bound(folder) as pm:
        machines = _machines(pm, folder, day)
    after = (_digest(folder / "pm_data.xlsx"), _digest(folder / "pm_app.db"))
    if before != after:
        raise ValueError("PM data changed during the read")
    return {"as_of": day.isoformat(), "source_sha256": {"workbook": before[0], "database": before[1]},
            "machines": machines, "limitations": LIMITATIONS}


def _machines(pm, folder: Path, day: date) -> list:
    log = _log_results(folder / "pm_data.xlsx")
    tasks = pm.read_tasks()
    machines = []
    for m in pm.read_machines():
        rows = []
        for t in (t for t in tasks if t["machine_id"] == m["machine_id"]):
            latest = pm.latest_completion(t["machine_id"], t["task_id"])
            completed, evidence, operator, source = None, "none", None, None
            if latest:
                completed = pm.parse_dateish(latest["completed_at"])
                operator = latest["operator_name"]
                columns = latest.keys()
                stored = latest["result"] if "result" in columns else None     # newer databases record it
                source = latest["source"] if "source" in columns else None
                verdict = stored or log.get((t["machine_id"], t["task_id"], completed.date().isoformat()))
                if verdict == "fail":
                    evidence = "failed_completion"
                elif not str(operator or "").strip() or verdict == "blank":
                    evidence = "unconfirmed_result"   # no operator, or a logged result that is neither Pass nor Fail
                else:
                    evidence = "verified_completion"
            elif t["last_completed_seed"] or t["next_due_seed"]:
                completed, evidence = t["last_completed_seed"], "baseline_seed"
            if evidence == "verified_completion" and t["frequency_days"]:
                due = completed.date().toordinal() + t["frequency_days"]
                status = "overdue" if due < day.toordinal() else "current"
                next_due = date.fromordinal(due).isoformat()
            else:
                status, next_due = "unverified", None
            rows.append({"task_id": t["task_id"], "task_name": t["task_name"], "frequency_days": t["frequency_days"],
                         "evidence": evidence, "record_source": source if latest else None,
                         "completed_at": completed.isoformat() if completed else None,
                         "operator": operator, "verified_next_due": next_due, "verified_status": status})
        con = sqlite3.connect(folder / "pm_app.db")
        con.row_factory = sqlite3.Row
        try:
            cols = {r[1] for r in con.execute("PRAGMA table_info(maintenance_requests)")}
            down_col = ", machine_down" if "machine_down" in cols else ""
            requests = [dict(r) for r in con.execute(
                f"SELECT request_number, priority, status, submitted_at, description{down_col} FROM maintenance_requests "
                "WHERE machine_id=? AND status!='Closed' ORDER BY submitted_at", (m["machine_id"],))]
        finally:
            con.close()
        machines.append({"machine_id": m["machine_id"], "machine_name": m["machine_name"],
                         "department": m["department"], "criticality": m["criticality"],
                         "tasks": rows, "open_requests": requests,
                         "availability": availability(m.get("availability", ""), rows, requests)})
    return machines


OUT_OF_SERVICE_WORDS = ("out of service", "out-of-service", "oos", "down", "unavailable", "retired",
                        "locked out", "tagged out")


def availability(designation: str, tasks: list, requests: list) -> dict:
    """Availability from explicit records only. Owner rule (Routing & Planning Bible C6):

    An overdue PM is an administrative condition, not evidence a machine is unavailable, and it never
    independently blocks quoting, routing, scheduling, job release or production. A missing completion
    record does not establish failure. Only an explicit out-of-service designation, a recorded breakdown
    (an open request marked "machine is down") or a scheduled maintenance reservation changes availability.
    PM Tracker records no reservations, so ``reservations`` says so rather than assuming none.
    """
    basis, warnings = [], []
    d = (designation or "").strip()
    if d and d.lower() in OUT_OF_SERVICE_WORDS:
        basis.append({"kind": "out_of_service_designation", "detail": f"Machines sheet Availability = '{d}'"})
    for r in requests:
        if r.get("machine_down"):
            basis.append({"kind": "recorded_downtime", "detail": f"open request {r['request_number']} marked machine down"})
    for t in tasks:
        if t["verified_status"] == "overdue":
            warnings.append({"kind": "pm_overdue", "task": t["task_name"], "due": t["verified_next_due"]})
        elif t["evidence"] == "failed_completion":
            warnings.append({"kind": "pm_failed_result", "task": t["task_name"], "completed_at": t["completed_at"],
                             "note": "repeat the PM; record a breakdown or out-of-service designation if the machine "
                                     "must not run"})
        elif t["evidence"] in ("none", "baseline_seed", "unconfirmed_result"):
            warnings.append({"kind": "pm_record_missing_or_unverified", "task": t["task_name"],
                             "evidence": t["evidence"]})
    state = "unavailable" if basis else "available"
    return {"state": state, "basis": basis, "pm_warnings": warnings,
            "pm_warnings_block": False,
            "reservations": "not recorded by PM Tracker",
            "rule": "PM lateness or missing PM records are warnings only; availability comes from explicit "
                    "downtime, out-of-service, failure or reservation records."}


def execute(request: dict) -> dict:
    if not isinstance(request, dict) or not {"version", "operation", "data_dir"} <= request.keys() \
            or set(request) - {"version", "operation", "data_dir", "as_of"}:
        raise ValueError("Invalid request envelope")
    if type(request["version"]) is not int or request["version"] != 1 or request["operation"] != "equipment_status":
        raise ValueError("Unsupported version or operation")
    return equipment_status(request["data_dir"], request.get("as_of"))


def main() -> int:
    if sys.argv[1:] == ["--capabilities"]:
        print(json.dumps(manifest(), sort_keys=True))
        return 0
    try:
        if sys.argv[1:]:
            raise ValueError("Unexpected arguments")
        raw = sys.stdin.buffer.read(1_000_001)
        if len(raw) > 1_000_000:
            raise ValueError("Request exceeds 1 MB")
        print(json.dumps({"ok": True, **execute(json.loads(raw))}, sort_keys=True))
        return 0
    except (ValueError, TypeError, KeyError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
