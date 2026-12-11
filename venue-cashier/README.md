# Rose Sale venue cashier

The venue cashier runs on one laptop with Flask, Waitress and an authoritative SQLite database. Cashiers connect over the private venue network. Trusted HTTPS enables the browser's offline checkout and recovery features. The neighboring sample and shift scheduler have their own deployment configurations.

## Practice preview

From this directory on Windows PowerShell, with Python installed:

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
$env:ROSE_DATA_DIR = Join-Path $env:LOCALAPPDATA ('RoseSale-preview-' + [guid]::NewGuid())
Remove-Item Env:ROSE_DATABASE, Env:ROSE_SESSION_SECRET, Env:ROSE_BACKUP_DIR -ErrorAction SilentlyContinue
$env:ROSE_PUBLIC_DEMO = '0'
$env:ROSE_VENUE_PREVIEW = '1'
$env:ROSE_HTTPS = '0'
$env:ROSE_HOST = '127.0.0.1'
$env:ROSE_PORT = '8766'
.\.venv\Scripts\python -m flask --app app init-db
.\.venv\Scripts\python -m flask --app app seed-demo
.\.venv\Scripts\python app.py
```

Open [the local preview](http://127.0.0.1:8766/) and sign in with practice ID `256299` for the cashier walkthrough or `256298` for the administrator walkthrough. The **Walkthrough** button reopens either guide.

## Venue setup

Set `ROSE_DATA_DIR` to a dedicated nonsynchronized disk location. For an existing installation, stop selling, sync the tills, verify a backup, run `python -m flask --app app init-db` against the venue data and start the new version at the same HTTPS origin. For a fresh venue, use `init-db`, then register actual operators with `python -m flask --app app add-user STUDENT_ID` (add `--admin` for administrators). Use separate IDs for each operator. Student-ID-only sign-in requires a trusted private network. Seed data belongs only in a disposable practice database.

Run one Waitress process with `python app.py`, listening on loopback behind a trusted local HTTPS proxy with `ROSE_HTTPS=1`. Configure backup storage and named custodians, verify a spare-machine restore, and complete the device rehearsal before opening.

- [Operator guide](docs/operations.md)
- [Offline setup](docs/offline-operations.md)
- [Recovery and backups](docs/recovery.md)
- [Two-device rehearsal](docs/two-device-drill.md)

## Tests

Install `requirements-dev.txt`, then run `python -m pytest -q`. Install Playwright Chromium with `python -m playwright install chromium` and run `python tests/browser_smoke.py` and `python tests/offline_browser.py` for checkout and recovery verification against disposable databases.
