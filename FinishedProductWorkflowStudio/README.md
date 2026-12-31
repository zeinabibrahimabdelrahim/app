# Finished Product Workflow Studio

**Version 2.2.0** · © Abdo - All rights reserved.

Finished Product Workflow Studio is a standalone Windows desktop application for coordinating finished-product samples between Receiving and Quality Control. It is a new project with its own database and upload folders; it does not read or modify the existing `FinishedProductWorkFlow` app or its data.

## What it includes

- Sample registration for single batches or ascending batch ranges, product/batch search, multi-status/stage/type/date filters, first/last paging, drag selection, editable sample details, workflow history, bulk comment/assignment actions, and a recycle bin.
- Per-user sample-table column selection, typed administrator-defined custom fields, saved accent/avatar colors, and profile photos shared across that user's open sessions.
- Configurable workflow status names and colors, admin-managed stages, sample types/subtypes, typed custom columns and status actions with comment, assignment and COA requirements; analyst assignment, per-role permissions and per-user allow/deny overrides.
- Multiple Excel/CSV COA files and PDF sample charts per sample, with upload, download, replacement and deletion.
- Product-based Excel/CSV/PDF validation records with product/file-name search, multi-file upload, download, replacement and deletion.
- General and direct chat, unread counts, message deletion, and an administrator chat switch.
- Searchable and filterable audit history, audit recording controls, sample history, and password-protected clear.
- PDF reports and saved/duplicated templates with paper size, orientation, columns, heading and footer; selected sample rows can be exported. The copyright notice is always printed.
- Workspace logo/background branding, manual and scheduled database/file backups with hours/days/weeks/months/years periods, archive download and restore, retention controls, and a password-protected factory reset.
- Automatic multi-window refresh from a shared local SQLite database. Each executable launch has an independent desktop session; the default poll interval is 3.5 seconds.

## First launch

The first launch creates a separate data directory:

- Windows: `%LOCALAPPDATA%\FinishedProductWorkflowStudio`
- Other platforms used for development: `$XDG_DATA_HOME/FinishedProductWorkflowStudio` or `~/.local/share/FinishedProductWorkflowStudio`

The database, uploads, backups and diagnostic log are stored there, not beside the executable. The first sign-in is `admin` / `admin123`; change the password immediately. New accounts are required to change their temporary password at first sign-in. Individual uploads and restore archives are limited to 512 MB.

The app and its service run locally and do not require internet access. They are available only while the host computer is on and the app is running; live refresh synchronizes open desktop sessions, it does not provide cloud hosting. The desktop uses PyWebView's default private mode, avoiding version-specific window arguments.

## Build on Windows

Use Python 3.14 and install the pinned packages:

```powershell
cd FinishedProductWorkflowStudio
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python tools/seal.py
python tools/build.py
```

The single-file executable is created at `dist\FinishedProductWorkflowStudio-2.2.0.exe`. The Windows build workflow runs the tests, packages the app, smoke-tests the packaged executable and publishes the executable as the `FinishedProductWorkflowStudio-2.2.0-windows-x64` Actions artifact.

After changing `src\static\`, run `python tools\seal.py` before a development launch or build. The app verifies the sealed UI assets at startup. This check is a tamper deterrent, not cryptographic source protection.

## Proprietary source and ownership

This is **not open-source software**. The project includes `LICENSE.txt` and the executable displays © Abdo and version 2.2.0, including in its Windows file properties and generated PDF reports. Keep the GitHub repository private and grant write access only to the project owner and people the owner authorizes.

Repository permissions are the actual control over who can edit the source. A program cannot technically prevent someone who already has a copy of its source or executable from altering that copy; the UI integrity manifest only detects casual changes to bundled UI assets.

## Performance and reliability checks

The focused test suite covers five independent local service sessions sharing one database, simultaneous writes and live revision visibility in all five, 32 concurrent sample registrations, indexed dashboard aggregates on 20,000 samples, responsive compact-sidebar targets, pagination, authorization, backup/restore and report generation. SQLite uses WAL mode, a 15-second busy timeout, per-request connections, and indexes for sample, attachment, audit, chat and validation lookups. The dashboard fetches only eight recent rows and aggregate counts; the sample register is paginated.
