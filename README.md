# PM-Tracker

Standalone preventive maintenance scheduling, equipment tracking, completion history and maintenance-request application. This public repository contains **generic application code and blank deployment assets only**. It does not contain real machine records or employee/site history.

## Available functionality

- Equipment and PM-task register, due-status dashboard, completion history, and maintenance requests.
- **Excel-first setup:** import a generic machines-only sheet, add PM tasks manually, or use a full spreadsheet for tasks, dated completion history and maintenance requests.
- QR machine pages, full or machines-only blank Excel templates, spreadsheet import, manual browser entry and Excel report export.
- Flask application served with Waitress for Windows-friendly deployment.
- Generic x64 Windows Server installer and an automatic startup Scheduled Task.

## Excel import and manual editing

See [Excel import and manual-entry guide](docs/EXCEL_IMPORT.md). The running application provides a **Machines Template** at `/machines-template.xlsx`, a **Full Excel Template** at `/template.xlsx`, and browser **Manual Entry** at `/manual-entry`.

The build pipeline packages **both** generic, empty templates into the Windows installer. Filled-in workbooks and actual PM histories must be kept private, never published in this repository or Actions.

## Windows Server deployment

Start with the [Windows Server installation guide](docs/WINDOWS_SERVER_INSTALL.md). Use the [latest successful main-branch Windows build artifact](https://github.com/danieloculus0-bot/PM-Tracker/actions/workflows/windows-server-release.yml), verify SHA256 values, and install **blank** before any separately approved data migration.

The installer uses `C:\ProgramData\PM Tracker` by default. The application keeps SQLite operational history (`pm_app.db`) separately from the machine/task workbook (`pm_data.xlsx`). Preserve both when updating or recovering an existing installation. GitHub Actions cannot access or migrate a private workstation's Flask/venv runtime or historical data.

## Developer smoke test (blank, synthetic workspace only)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

Run those commands from a **fresh, disposable clone**, never the active site's working directory. The app uses its **process working directory** for `pm_app.db` and `pm_data.xlsx`, so do not run a test launch from any folder containing live data. The generic example binds `0.0.0.0:5000`; keep tests on trusted, isolated networks.

See [PM Tracker smoke CI](https://github.com/danieloculus0-bot/PM-Tracker/actions/workflows/smoke.yml) and [generic Windows build CI](https://github.com/danieloculus0-bot/PM-Tracker/actions/workflows/windows-server-release.yml) for current results. Build success is not proof of a successful site deployment.

## Data and safety boundaries

Do not commit or upload real assets, maintenance records, exports, site configuration, production information, or credentials to GitHub, including issues and Actions logs. Use only invented synthetic fixtures. `site_config.example.json` is a neutral template; customize the private `site_config.json` only on the target installation.

The application does not implement machine isolation, LOTO verification, user authentication, TLS termination, or production ERP integration. PM task notes are not substitutes for actual safety procedures.

See [AGENTS.md](AGENTS.md) for public-repository confidentiality rules.

## Overdue PM is a warning, never a block (owner rule)

An overdue preventive-maintenance task is an administrative condition, not evidence that a machine is unavailable. It must never on its own block quoting, routing, scheduling, job release or production, and a missing completion record does not establish machine failure. PM Tracker shows overdue work prominently, and its capability receipt (`python -m pm_capabilities`) reports each machine's `availability` separately:

- `state` is `unavailable` **only** for an explicit `Availability` designation on the Machines sheet (`Out of Service`, `Down`, `Unavailable`, `Locked Out`, `Tagged Out`, `Retired`) or an open maintenance request marked **Machine is down**.
- `pm_warnings` lists overdue, failed-result and missing or unverified PM records, and `pm_warnings_block` is always `false`.
- `reservations` says `not recorded by PM Tracker`. Scheduled maintenance reservations belong to the scheduler and are not assumed absent.

Consumers (AXIOM, EZ Methods, BEAN) must honor this split. Regression tests: `tests/test_pm_never_blocks_availability.py`. The full rule is in the AXIOM Routing & Planning Doctrine (`docs/ROUTING_PLANNING_DOCTRINE.md` in Axiom_Beta), section *Equipment availability*.
