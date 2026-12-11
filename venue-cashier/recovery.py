"""Consistent SQLite snapshots and a staged-spare verification tool."""
import hashlib
import json
import os
import sqlite3
import subprocess
import time
import zipfile
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path


def utc():
    return datetime.now(timezone.utc).isoformat()


def independence(source, destination):
    source, destination = Path(source).resolve(), Path(destination).resolve()
    if os.name == 'nt':
        if str(destination).startswith('\\\\'):
            return 'unknown: network share; verify independent host/storage and credentials with operator'
        def disk(path):
            drive=path.drive.rstrip(':').upper()
            if len(drive)!=1 or not drive.isalpha():return None
            command=f"Get-Partition -DriveLetter {drive} | Get-Disk | Select-Object -ExpandProperty Number"
            result=subprocess.run(['powershell','-NoProfile','-NonInteractive','-Command',command],capture_output=True,text=True,timeout=10)
            return result.stdout.strip() if result.returncode==0 else None
        try:
            first,second=disk(source),disk(destination)
            if first and second:return 'independent physical disk detected' if first!=second else 'same physical disk — not independent'
        except (OSError,subprocess.TimeoutExpired):pass
    else:
        if source.stat().st_dev == destination.parent.stat().st_dev:return 'same filesystem — not independent'
    return 'unknown: operator must verify physical independence'


def verify(path):
    path=Path(path).resolve()
    with closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True)) as conn:
        integrity=conn.execute('PRAGMA integrity_check').fetchall()
        foreign=conn.execute('PRAGMA foreign_key_check').fetchall()
        tables={row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'sales','sale_items','payments','users','settings'}.issubset(tables):raise ValueError('Not a complete Rose Sale database.')
        counts={t:conn.execute(f'SELECT count(*) FROM {t}').fetchone()[0] for t in ['sales','sale_items','payments','operations','stock_ledger','cash_movements','offline_grants','devices','grant_control','physical_returns','paper_ranges','paper_entries'] if t in tables}
        negative=conn.execute("SELECT location,product_id,sum(quantity) FROM stock_ledger WHERE location NOT LIKE 'returned:%' GROUP BY location,product_id HAVING sum(quantity)<0").fetchall() if 'stock_ledger' in tables else []
        installation=conn.execute("SELECT value FROM settings WHERE key='installation_id'").fetchone()[0]
        missing=conn.execute('SELECT id FROM sales WHERE id NOT IN (SELECT sale_id FROM payments)').fetchall()
    return {'verified_at':utc(),'ok':integrity==[('ok',)] and not foreign and not negative and not missing,
            'installation':installation,'counts':counts,'legacy_schema':'stock_ledger' not in tables,'foreign_key_errors':foreign,'negative_stock':negative,'missing_payments':missing,
            'integrity':integrity,'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}


def backup(database,destination,root,data_dir,signing_key=None):
    destination=Path(destination).resolve()
    partial=destination.with_name(destination.name+'.partial')
    status_path=Path(data_dir)/'backup-status.json'
    status=json.loads(status_path.read_text()) if status_path.exists() else {}
    lock_path=Path(data_dir)/'backup.lock'
    lock_fd=None
    owns_partial=False
    try:
        lock_fd=os.open(lock_path,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
        if destination.exists():raise ValueError('Backup destination already exists.')
        if not destination.parent.is_dir():raise ValueError('Backup parent directory must exist.')
        if partial.exists():raise ValueError('Partial backup already exists; investigate before retrying.')
        owns_partial=True
        source_uri=Path(database).resolve().as_uri()+'?mode=ro'
        with closing(sqlite3.connect(source_uri,uri=True,timeout=30)) as source, closing(sqlite3.connect(partial)) as target:
            source.backup(target)
        os.chmod(partial,0o600)
        report=verify(partial)
        if not report['ok']:raise ValueError('Snapshot verification failed.')
        os.replace(partial,destination)
        report.update(destination=str(destination),independence=independence(database,destination),created_at=utc())
        manifest=destination.with_suffix(destination.suffix+'.manifest.json')
        manifest.write_text(json.dumps(report,indent=2),encoding='utf-8')
        # Recovery code/assets/config accompany the SQL snapshot; no active database copy.
        bundle=destination.with_suffix(destination.suffix+'.recovery.zip')
        with zipfile.ZipFile(bundle,'x',zipfile.ZIP_DEFLATED) as archive:
            root=Path(root)
            for pattern in ['*.py','requirements*.txt','schema.sql','README.md','templates/*.html','static/*','docs/operations.md','docs/offline-operations.md','docs/recovery.md']:
                for file in root.glob(pattern):
                    if file.is_file():archive.write(file,file.relative_to(root).as_posix())
            secret=Path(data_dir)/'session-secret'
            if signing_key:archive.writestr('recovery-private/session-secret',signing_key)
            elif secret.exists():archive.write(secret,'recovery-private/session-secret')
            archive.writestr('recovery-config.json',json.dumps({key:value for key,value in os.environ.items() if key in ('ROSE_HOST','ROSE_PORT','ROSE_HTTPS','ROSE_BACKUP_SECONDS')},indent=2))
        os.chmod(bundle,0o600);os.chmod(manifest,0o600)
        status.update(last_success=report,last_failure=None)
        return report
    except Exception as error:
        status['last_failure']={'at':utc(),'error':str(error),'destination':str(destination)}
        raise
    finally:
        temporary=status_path.with_name('backup-status-'+str(os.getpid())+'-'+str(time.time_ns())+'.tmp')
        temporary.write_text(json.dumps(status,indent=2),encoding='utf-8');os.replace(temporary,status_path)
        if owns_partial and partial.exists():partial.unlink()
        if lock_fd is not None:
            os.close(lock_fd);lock_path.unlink()


def watch(database,folder,seconds,root,data_dir,signing_key=None):
    if seconds<60:raise ValueError('Backup interval must be at least 60 seconds.')
    while True:
        name='rose-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%f')+'.sqlite'
        try:backup(database,Path(folder)/name,root,data_dir,signing_key)
        except Exception:pass  # Persisted failure status is visible in the administrator dashboard.
        time.sleep(seconds)
