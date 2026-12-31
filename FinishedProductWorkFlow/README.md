# Finished Product Samples Work Flow

A standalone Windows desktop application that organises the sample workflow between the **Receiving Department** and the **Finished Product Department** (QC laboratory).

- **No browser, server or internet connection is needed.** Double-click `FinishedProductWorkFlow.exe` — it opens its own native desktop window (Microsoft Edge WebView2, built into Windows 10/11).
- Every launch opens an independent window with its own login, so several analysts can work at the same time on the same computer. All windows share the same data and each window runs its own background service process, so opening several windows stays as fast as opening one.

## Files

| File | Purpose |
| --- | --- |
| `FinishedProductWorkFlow.exe` | The application (single-file Windows executable, version 1.1.3). Copy it anywhere and run it. The version is shown at the bottom of the sign-in screen and as **File version** in Properties → Details; the build leaves only this one copy in the folder. |
| `src\` | Python source code (`main.py` is the entry point, `static\` holds the user interface). |
| `tests\smoke_test.py` | End-to-end test (337 checks) used to verify every feature. |
| `src\protect.py`, `src\integrity.py` | Fixed copyright notice and the sealed integrity manifest (see **Copyright and code protection**). |
| `tools\rebuild.py` | Owner-only build tool: regenerates `src\integrity.py` and rebuilds `FinishedProductWorkFlow.exe` (uses `tools\version_info.txt` for the Windows Properties → Details copyright/owner fields). |
| `tools\make_logo.py` | Regenerates `src\static\logo.png` and `src\static\icon.ico`. |

## First start

1. Put `FinishedProductWorkFlow.exe` in a writable folder (for example `D:\FPWF\`). **Do not put it in `C:\Program Files`** — the program saves its data in a folder beside the exe.
2. Double-click it. On first start it creates `FinishedProductWF_Data\` next to the exe.
3. Sign in with the default administrator account:

   - Username: **`admin`**
   - Password: **`admin123`**

4. Open **Admin → Users** and create the real accounts (Receiving, Supervisor, Analyst, Section Head, …), change the admin password, and adjust roles/permissions as needed.

## Where data is stored

Everything lives in **`FinishedProductWF_Data\`** beside the exe:

| Path | Contents |
| --- | --- |
| `fpwf.db` | Database: samples, workflow, users, audit trail, chat, templates … |
| `uploads\coa\` | Uploaded COA files (Excel) |
| `uploads\chart\` | Uploaded Sample Chart files (PDF) |
| `uploads\validation\` | Excel Sheet Validation files (Excel or PDF) |
| `uploads\branding\` | Custom logo / background image, default logo for PDF headers |
| `uploads\avatars\` | User profile photos |
| `backups\` | Automatic and manual backup archives (`.zip`) |
| `ui_profile\`, `ui_profile_2\`, … | WebView2 window cache — one separate profile folder per open window (recreated automatically) |
| `fpwf_events.log` | Diagnostic record of window life-cycle events (window opened, page loaded, window closed) |
| `fpwf_error.log` | Written only when something goes wrong (failed start, restarted background service) |

### Moving the program

Move the `.exe` to a new folder; you do not have to move the data folder. On the next launch the program finds the previous data folder (its location is remembered in `%APPDATA%\FinishedProductWF\location.json`) and copies it beside the new exe location. If you move the whole folder (exe + data together), the data simply travels with it.

### Backup and restore

- **Admin → Data & Backup** shows the data location, the backup settings, and all archives.
- Backups are `.zip` files containing the database **and** all uploaded COA, Sample Chart and Excel Sheet Validation files. They run automatically at the period set by the administrator — in hours, days, weeks, months or years (default: every 24 hours, keeping the last 10; 0 turns automatic backup off) and can be created at any time with **Backup Now**. Already-compressed files (PDF, Excel, images) are stored without re-compression so backups stay fast, and the program checks free disk space before starting a backup and reports a clear message instead of failing halfway.
- From the same tab you can download an archive, **restore** it (the program reloads), delete old archives, or **import** an archive file from another computer and restore from it — the complete way to move data to a new PC.
- **Factory Reset (administrators only):** wipes every table, every uploaded file (COA, Sample Chart, Excel Sheet Validation, avatars, branding) and all backups, then re-creates the default database. It requires typing `DELETE ALL DATA` **and** the administrator password. Every open window is signed out immediately.

## Excel Sheet Validation

A separate **Excel Sheet Validation** section (its own sidebar entry) lets a Supervisor or Section Head keep validation files per product:

- **Register a product** by name (unique, case-insensitive), rename or delete it (deleting removes its files).
- **Upload one or many files at once** per product — Excel (`.xlsx`, `.xlsm`, `.xls`, `.csv`) or PDF.
- **Download** (opens/saves the file), **Replace** (uploads a new version and removes the old file) or **Delete** a single file, with search across products and file counts per product.
- All actions are written to the audit trail.
- Five dedicated permissions — `validation.view`, `validation.download`, `validation.upload`, `validation.replace`, `validation.delete` — are granted by default to **Finished Product Supervisor** and **Section Head**, and the administrator can grant or revoke each one for any role in **Admin → Roles** (or as per-user overrides).

## Feature overview

- **Registration (Receiving):** product name, batch number (single or a From → To range expanded automatically), date, time, stage, sample type, type detail (Initial/Final, Bulk 10 Samples / Bulk Filling / Stripping), per-batch comment, optional custom columns. The same product/batch can be registered again when stage or sample type differ.
- **Workflow:** Registered → Received → Pending → (assign analyst) → Ongoing → upload COA → Completed → Reviewed (records reviewer) → Approved (records approver). **OOS** and **Awaiting** can be set from any status and require a comment. Every change is written to the history and audit trail. Administrators can add statuses, edit colours, and add or edit workflow actions in **Admin → Workflow**.
- **Selection & bulk actions:** click rows or click-and-drag across rows to select several; bulk edit, bulk status change, bulk comment, bulk assign, bulk delete. Filters by product, batch, date, status (multi-select). The samples table loads one page at a time (100 samples per page) with First / Prev / Next / Last navigation, so it stays responsive even with tens of thousands of samples.
- **Files:** every sample can hold several COA (Excel) and several Sample Chart (PDF) files — upload, preview, download, replace, delete; counts are shown in two table columns.
- **Users & permissions:** per-window login; Administrator creates/deletes users, activates/deactivates them, resets passwords, chooses custom roles, sets permissions per role **and** per-user overrides (allow or deny any single action, cross-role). Deleting a user either keeps the username in history or purges the account.
- **Chat:** a General room and private one-to-one chats, unread counters, badge and toast notifications. Users can delete their own messages; moderators can delete any message.
- **Chat on / off and who can chat:** an administrator-only **Chat enabled** switch at the top of the Chat tab turns chat on or off for **everyone** at once; while it is off nobody can open chats or send messages (existing messages are kept and come back when chat is turned on again), it takes effect in every open window within seconds, and every change is written to the audit trail. In addition, access is controlled by permissions the administrator sets per role (**Admin → Roles**) and per person (**Admin → Users → Permissions**): `chat.use` (open the Chat section) together with `chat.general` (General room), `chat.private` (private chats) and `chat.moderate` (delete any message). By default Receiving Analyst, Finished Product Supervisor, Analyst and Section Head have `chat.use`, `chat.general` and `chat.private`; a per-person deny always wins over the role.
- **Reports:** export the viewed samples or the selected samples as a bold black PDF (Report tab), and design your own report templates (paper size, orientation, columns, blocks, header/footer, logo).
- **Audit trail:** global searchable log plus per-sample history; recycle bin for deleted samples with restore and permanent delete.
- **Audit trail controls (Administrator):** a switch at the top of the Audit Trail tab turns recording **on or off** for the whole application (administrator accounts only). While it is off, no new audit entries are written (logins, edits and the like still work normally) and a banner reminds users; existing entries stay visible. The **Clear Audit Trail** button permanently deletes all audit trail records (including per-sample history) after typing `CLEAR AUDIT TRAIL` and your password. Clearing is controlled by the `audit.clear` permission: Administrator accounts always have it, and the administrator can grant or deny it for any role in **Admin → Roles** or for any single person in **Admin → Users → Permissions**. When recording is on, the clear operation itself is written to the audit trail.
- **Appearance & layout:** editable status colours, avatar colour or photo, background image, custom logo, selectable and custom columns, resizable/dockable details panel — all remembered per user.
- **Help:** the **Help** tab inside the program explains every field and parameter.
- **Copyright:** **© Abdo** — shown on the login screen, in the top bar, in **Help → About, Copyright & Protection**, as a read-only notice in **Admin → Appearance**, and at the start of the footer of every PDF report (also when a report template defines its own footer).

## Copyright and code protection

- **Windows file properties.** Right-click `FinishedProductWorkFlow.exe` → **Properties → Details** shows the copyright (**Legal copyright: © Abdo - All rights reserved.**, **Company: Abdo**), product name and version; the built program also re-checks these values at start-up and refuses to run if the file's copyright information was changed.
- **Permanent copyright © Abdo.** The notice is defined once in the protected code (`src\protect.py`) and cannot be edited, replaced or removed from inside the program: there is no setting or API for it, `Admin → Appearance` rejects any attempt to send a copyright field (HTTP 403), the database layer refuses to store a `copyright` setting and any row inserted by hand into the database is deleted at start-up, and the copyright value itself is checked against the sealed manifest on every start.
- **Locked code.** `src\integrity.py` is a sealed manifest holding the SHA-256 digests of the compiled code of every protected Python module and of every static UI file. On every start (the window process and each background service process) the program re-computes these digests and refuses to start if any module, constant or UI file was modified, if the manifest was edited by hand (seal check), or if a debugger is attached to the built program. While running, every UI file request is checked against the manifest and a modified file is refused (HTTP 503). The built `.exe` contains no source code (bytecode only) and is rebuilt only with the owner tool below.
- **Honest limit:** no program that runs on a computer can be made 100 % impossible to reverse-engineer. These measures stop casual editing, patching of files, database tricks and debugger tampering and keep the copyright notice bound to the official build; they are not a cryptographic guarantee against a determined expert with full access to the machine. Keep the `src\` and `tools\` folders private to the owner.

## Build from source (optional) — owner only

Requires Python 3.14 with the latest `flask`, `waitress`, `openpyxl`, `reportlab`, `pillow`, `pywebview`, `pyinstaller` (built and tested with Python 3.14.5, Flask 3.1.3, waitress 3.0.2, openpyxl 3.1.5, reportlab 5.2.0, pillow 13.0.0, pywebview 6.2.1, PyInstaller 6.22.3).

```bat
:: only regenerate src\integrity.py (for development runs)
python tools\rebuild.py --manifest-only

:: regenerate src\integrity.py and rebuild FinishedProductWorkFlow.exe
python tools\rebuild.py
```

After any change to `src\`, run `python tools\rebuild.py` again. Editing any protected file without regenerating the manifest makes the application refuse to start (by design). The tool prints the SHA-256 of the finished exe.

## Performance, reliability and multi-window use

- **Two processes:** the window (UI) and the background service run as separate processes. Heavy work such as PDF generation never freezes the window; the window keeps responding (it shows a short loading screen while the service starts, which normally takes under a second).
- **Self-healing:** the window watches its background service. If the service ever stops unexpectedly — or is still running but stops answering for more than 30 seconds — it is restarted automatically on a new port and the window reloads into the app; startup problems are shown on screen instead of the window hanging, and details are written to `FinishedProductWF_Data\fpwf_error.log`. The health check uses a dedicated `/api/health` address that does not read the database, talks to `127.0.0.1` directly (bypassing any system proxy) and accepts any HTTP answer as "alive", so a busy or momentarily unavailable data file can never be mistaken for a dead service — which would have restarted it on a new port and signed the window out. Window life-cycle events are recorded in `fpwf_events.log`.
- **Large data:** SQLite runs in WAL mode with `busy_timeout` (15 s for waiting writers), `synchronous=NORMAL`, a larger per-connection cache and in-memory temp tables; indexes cover status, date, product+batch, assignee, creator, audit entity and chat lookups; the audit-trail action list is cached; `PRAGMA optimize` runs only when the database is created or migrated, so opening extra windows takes no write lock. Tested on a database with 20 000 samples, 320 000 audit rows and 20 000 messages (~50 MB): sample list pages 17–36 ms, status filter 12 ms, date filter 37 ms, live poll 15 ms, sample detail 8 ms, audit page 24–30 ms, full-text search ~130 ms, backup 1.7 s.
- **Several windows at once:** every window gets its own background service process, its own port and its own WebView2 profile folder, so heavy work in one window does not slow or freeze the others; all windows share the same database safely (SQLite WAL + immediate transactions + busy timeout). Opening a window only reads the shared database (no write lock unless the database is new or being upgraded; filesystems without WAL support fall back to the default journal instead of failing). Each service keeps a light read snapshot open for its lifetime: in WAL mode it blocks neither readers nor writers, but it stops SQLite from deleting and recreating the `-wal`/`-shm` files every time the last connection closes — with several windows polling, that constant create/delete cycle could make a new connection fail with `disk I/O error` on Windows (especially with a virus scanner watching the data folder). Opening a connection and starting a transaction now retry briefly on such transient errors (`disk I/O error`, `database is locked/busy`, `unable to open database file`), and the error log / screen message reports "system is busy" instead of a raw failure. File uploads, permanent deletions and window-close saves do their disk work outside the database write lock, and every write retries briefly if another window is writing. A backup restore is written into the live database page-by-page through SQLite, so other open windows never see a half-written file. A factory reset, password change or user deactivation in one window signs out affected sessions in all other open windows. Tested with 3 windows at once: concurrent login, live polling, simultaneous registrations and cross-window visibility with zero errors, and while one window ran 6 parallel PDF exports the other two kept answering in 6–7 ms on average (all three windows stayed responsive to UI pings at every moment).
- **Local availability:** the app and its background service run on the Windows computer; this is not a hosted service and cannot stay available when that computer is off or asleep. The desktop window supervises and restarts its local service after a crash or sustained health-check failure. Up to 64 simultaneous windows receive separate browser profiles; if all profile slots are occupied, another launch reports a clear error rather than sharing a profile and risking session data.
- **Real-time sharing between windows:** every window is an independent session, signed in with its own account, yet changes made in one window — samples, files, statuses, chat messages, Excel validation, recycle bin, audit trail, users, roles, permissions, statuses and workflow actions — appear in the other open windows within a few seconds without pressing Refresh. The change marker keeps working even when audit recording is switched off, a window refreshes the moment it receives focus again, and if an administrator changes a signed-in user's role, permissions or profile in one window, the affected window updates its tabs, buttons and filters on its own.
- **Automatic repair of the shared database index:** in WAL mode SQLite keeps a small shared index file (`fpwf.db-shm`) that every window's service reads through. If several windows ever leave that shared index out of step with the data log (`fpwf.db-wal`), SQLite starts answering "database disk image is malformed" to every query — the window then shows Offline or an error even though the data itself is intact. The service now recognises that error, rebuilds the shared index from the data log immediately (SQLite validates the log frame by frame: every valid committed change is kept and only frames failing their checksum are dropped — the same result as a normal reopen) and the very next request in every open window succeeds, so the live indicator recovers within a second.
- **Stuck startup window closed cleanly:** a window whose browser never finishes loading the page (a rare WebView2 stall that left the window on the loading screen and, when force-closed, produced the Windows warning "Failed to remove temporary directory …\_MEI…") is now noticed by a watchdog: after 45 seconds without the page load returning (or 3 minutes without the app finishing startup) it stops the window's background service, records `window-stuck` in `fpwf_error.log` / `fpwf_events.log` and closes the window cleanly so the temporary folder is removed without any warning. Each background service also starts watching its window process before anything else and every service stop waits until the process has really ended, so a service can never keep holding the program's temporary folder after its window is gone.
- **Live indicator:** every request in the window has a hard timeout (polls: 12 s), the live poll loop is self-scheduling (a slow or stuck poll can never freeze it), a rendering error in one panel never marks the connection as offline, and returning to or focusing the window triggers an immediate refresh. Short stalls — for example while another window is starting — are retried quickly and quietly; the indicator turns Offline only after three failed polls in a row and returns to Live on its own. If a signed-in window cannot reach its own service for more than about 35 seconds it reloads itself quietly (the sign-in is kept) to rebuild its connection; an error answer from the service itself (it is alive, only busy) never triggers that reload. When a page is reloaded while signed in, the window retries for up to about 12 seconds to restore the session; if the service still does not answer, the sign-in is kept, the sign-in screen shows "Reconnecting to the background service…" and the window keeps retrying quietly every 5 seconds until the service answers and the session resumes on its own. A sign-in is only cleared when the service explicitly answers that the session is no longer valid (expired after 24 hours, account deactivated, password changed, or a factory reset).
- **Backups** run in the background thread of the service; the automatic backup is claimed atomically so several open windows never create duplicate automatic backups at the same time.

Development server without a window (after `python tools\rebuild.py --manifest-only`): `python src\main.py --server-only --port 8765` (uses `devdata\` as its data folder). Run the API test against a freshly started server with `FPWF_URL=http://127.0.0.1:8765 python tests\smoke_test.py`.

© Abdo
