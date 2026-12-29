# Backup and restore

PIOS keeps everything under `runtime_data\`:

- `pios.db` holds projects, requirements, test cases, runs and the audit trail.
- `projects\<project-id>\` holds uploaded documents, evidence, screenshots, scripts and reports.

A PIOS backup is one zip file that holds both, so it can bring back the whole install.

## What is in a backup

Each backup is named `pios-backup-YYYYMMDD-HHMMSS[-label].zip` and is saved in `runtime_data\backups\`. It contains:

| File | Purpose |
|---|---|
| `pios.db` | Copied with SQLite's online backup, so the copy is consistent even while PIOS is running |
| `projects/**` | Every project's files and evidence |
| `manifest.json` | When the backup was made, the PIOS version, the database revision, row counts, and a SHA-256 hash for every file |
| `RESTORE.txt` | The manual restore steps from this page |

Backups are separate from **Reset project**. A reset clears the data of one project. A restore replaces all PIOS data with the contents of a backup.

## Making a backup

In PIOS, go to **Project settings → Backups and restore → Back up now**. PIOS verifies each new backup straight away. A backup that fails verification is never reported as good.

PIOS also saves a database snapshot automatically, `runtime_data\backups\before-migration-<time>.db`, before it upgrades an existing database.

**Keep a copy somewhere else.** Backups are saved on the same disk as PIOS. Copy them to another drive or a network share regularly.

## Verifying a backup

Choose **Verify** next to a backup. PIOS:

1. re-checks every file's SHA-256 hash against `manifest.json`;
2. runs SQLite's `PRAGMA integrity_check` on the database copy;
3. compares the row counts with the counts recorded when the backup was made.

API: `POST /backups/{name}/verify`. The response is `{ok, checked, problems}`.

## Restoring from inside PIOS (recommended)

1. Stop any running exploration or Live QA run. PIOS refuses to restore while a run is in progress.
2. Choose **Restore…** next to the backup, type `RESTORE`, then choose **Restore now**.

PIOS then:

1. verifies the backup, and stops without changing anything if verification fails;
2. saves the current state as a backup named `pios-backup-…-before-restore.zip`, so the restore can be undone;
3. copies the backed-up database into place;
4. moves the current `projects` folder to `runtime_data\replaced\projects-<time>` (it is never deleted), then extracts the backed-up project files;
5. upgrades the restored database to the current schema if it came from an older PIOS version.

API: `POST /backups/{name}/restore` with body `{"confirm": "RESTORE"}`.

## Restoring by hand (when PIOS will not start)

1. Stop PIOS by closing the start window or ending the process listening on port 8001.
2. Copy the current `runtime_data` folder somewhere safe.
3. Unzip the backup into a new, empty folder.
4. Copy `pios.db` from the unzipped folder over `runtime_data\pios.db`.
5. Rename `runtime_data\projects` to `projects-old`, then copy the `projects` folder from the backup into `runtime_data`.
6. Start PIOS with `scripts\start.ps1`. It upgrades an older database automatically. Any problem is shown on the Setup page and at `http://127.0.0.1:8001/health`, which returns status 503 with "Database needs attention: …".

## Limits

- Evidence file paths are stored as absolute paths. Restore to the same install folder (`C:\Users\BAPS\Documents\QA Operating System`), or the evidence links will not open.
- Saved logins live in Windows Credential Manager and are not part of the backup. Re-enter them after moving to a new computer.
- Only the local SQLite database is supported. When a different `DATABASE_URL` is configured, the backup endpoints return 501.
