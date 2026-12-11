# Backups, restore and reconciliation

## Configure and protect backups

Use an encrypted external drive on a **different physical disk**, or a controlled independent network backup host. A second folder/partition on the laptop is not independent. Set restrictive NTFS permissions to the event service account and named custodians; on POSIX, files are created owner-only. Python `chmod` is not a substitute for Windows ACLs or volume encryption. Recovery ZIPs include the signing key and may include device credentials in operation history: never publish, email casually, or upload these files to the public sample.

```powershell
$env:ROSE_DATA_DIR = "$env:LOCALAPPDATA\RoseSale-event-2027"
$env:ROSE_BACKUP_DIR = "E:\RoseSaleProtectedBackups"
$env:ROSE_BACKUP_SECONDS = "900"
$env:ROSE_ADMIN_CONTACTS = "Primary: actual name and contact; Deputy: actual name and contact"
$env:ROSE_HTTPS = "1"
.\.venv\Scripts\python -m flask --app app init-db
.\.venv\Scripts\python app.py
```

Create/protect the destination folder and unlock its encrypted volume first. With both backup variables set, the local server starts a backup worker immediately and every configured interval thereafter (minimum 60 seconds). It stops when the server stops; there is no promise of laptop-off backups. Alternatively run `python -m flask --app app backup-watch` as one supervised worker. Do not start both schedules. Ad hoc backup:

```powershell
.\.venv\Scripts\python -m flask --app app backup E:\RoseSaleProtectedBackups\closing.sqlite
.\.venv\Scripts\python -m flask --app app verify-backup E:\RoseSaleProtectedBackups\closing.sqlite
.\.venv\Scripts\python -m flask --app app readiness
```

The destination must not exist. Each successful backup produces a SQL snapshot, `.manifest.json` with integrity/foreign-key/stock checks and SHA-256, and `.recovery.zip` containing application code, schema, requirements, templates/static assets, selected nonsecret environment settings and the **active signing key**. SQLite's supported online `Connection.backup()` API is used, not file copying from a live WAL database. Preserve all three files. The manifest detects accidental corruption; it is not an independent authenticity signature. Protect custody of the backup itself.

Products → Stock, cash and backup operations → Refresh reports last successful snapshot, last failure, configured interval and overdue status. Windows compares physical disk numbers when available. Same-disk storage is explicitly non-independent; network shares and unidentifiable mounts are **unknown**, requiring operator verification of independent host/storage and access. The readiness command intentionally fails conservative automated checks for unknown independence; attach a named operator's documented verification instead of pretending an environment flag proves it. No independent destination is required for development; one is required before event opening.

Only one snapshot per data directory runs at a time, using `backup.lock`. If the process crashes, stop all backup workers, check no snapshot is still running, preserve any `.partial` file for investigation, and remove a stale lock only after that check. Backup errors preserve the previous successful status. Failure or unplugged media must be dealt with during selling; a configured interval is not proof that snapshots are succeeding.

Retain multiple generations and copy verified closing bundles into organizational custody. No automatic pruning is performed. Back up the organization's router/Caddy configuration and TLS recovery credentials separately on encrypted media; the application does not own them. Include the event roster with original internal cashier IDs, paper ranges and named access holders.

## Restore to an isolated spare — never over production

1. Disconnect/fence the failed primary from the venue. Stop selling or use assigned paper ranges. Gather the latest independently verified bundle and all retained device exports, server operation-journal exports, paper books and bank/merchant evidence. Write down the snapshot time and missing interval.
2. On a spare, create a **new** application folder and a new local data directory. Extract the code/assets from the recovery ZIP there. Copy the **closed SQL snapshot** into that directory as `rose.sqlite`; do not bring WAL/SHM files from another database. Copy `recovery-private/session-secret` to `session-secret` inside that new data directory and restrict its ACL. Do not log or distribute this key. If the key is unavailable, original signed recovery proofs cannot be verified: stop automated operation replay and reconcile from trusted evidence.
3. Install Python and `requirements.txt` in a new virtual environment. Recreate environment variables for the spare, then run `init-db` against **only that spare**. Existing legacy allocations lacking the new stock-control metadata are quarantined as `legacy`, never automatically made available. Legacy open shifts without a registered device credential must be reconciled and quarantine-closed, then a new device-bound shift can open. Existing unknown stock is not automatically returned or reissued. Do not seed demo data. Preserve the snapshot's installation ID so device recovery files still match.
4. Run `verify-backup` against a staged copy and retain its JSON report. The command refuses the configured active production database. It opens the copy read-only, checks SQLite integrity/foreign keys, missing payments and negative inventory balances, and reports counts/installation/checksum. Compare the checksum with the protected manifest. Verification does not prove physical money/stock correctness.
5. Administrator access normally comes from the restored users table. If an authorized operator was created after the snapshot, verify their original ID/role against the retained roster, set `ROSE_RESTORE_MODE=1` **on the isolated spare only**, and run `restore-user STUDENT_ID --id ORIGINAL_INTERNAL_ID [--admin]`. Conflicting identities are refused. Never renumber a different cashier to make an import fit. `add-user STUDENT_ID --admin` can create a new emergency custodian account if needed, but that account must not upload another cashier's queue or replay their operations. Remove restore mode after recovery.
6. Restore stable venue DNS/hostname and trusted HTTPS on the spare. Install the recovered organizational certificate/config or generate a new locally trusted CA and install its root on all devices through normal trust settings. Do not bypass certificate warnings. Stable HTTPS hostname/port preserves each browser's IndexedDB origin; changing it hides that browser's records. Keep the spare isolated from selling until reconciliation is signed off.

## Snapshot older than retained records

Restoring an old snapshot can reuse later integer sale/receipt/shift/product IDs. **Do not resume selling immediately and do not deduplicate by receipt number or timestamps.** Transaction UUIDs and operation UUIDs are the identity. All operator writes retain their immutable payload, actor, result and server-signed recovery proof. Receipt-targeted payment/fulfillment/restock actions also carry the original sale UUID, so an integer ID reused for another sale is rejected rather than affecting the wrong customer.

On each original device, export all retained sales and operation records before changing anything. Preserve the source files unchanged. Under the original cashier on the staged spare, import recovery files and choose **Recovery: revalidate retained records**. That device's new selling/background retries are paused. Manual Sync attempts retained operations in creation order, uploads retained sale UUIDs, and retries dependent operations; unresolved dependencies/conflicts remain visible and retained. Normal import alone does not prove the restored server has an acknowledged device copy, hence this explicit revalidation step. A proof permits restoration of the original grant window/catalog, **not a fresh eight-hour authorization**. Never alter a submitted payload or invent a replacement UUID to get past a conflict.

Reconstruct and approve an ordered reconciliation plan across **all** devices. Device clocks are not a trustworthy global ordering, so manual Sync is an aid, not an automatic multi-device disaster merge. Before replaying financial actions, verify original sale UUIDs and original result IDs against the retained receipt. If an object ID conflicts, stop: the API refuses mismatched original result IDs or sale UUIDs. Do not patch a payload's integer target and resubmit under a new UUID.

| Operation | Recovery evidence and safe replay |
| --- | --- |
| Account/device and shift opening | Restore original cashier IDs/roles, then original opening operation/device binding. Device secrets are in protected original opening records; never clone a live profile. Verify the original shift ID before further replay. |
| Product/pricing changes | Replay retained catalog operations in dependency order; verify original product and revision IDs before issuing/restoring grants. Missing catalog evidence requires investigation, not arbitrary client prices. |
| Warehouse receipt, opening allocation | Replay original operation UUIDs; grant IDs derive from operation UUIDs. Signed proof preserves original catalog and expiry. Verify warehouse reservations and physical custody before accepting later sales. |
| Sale, including pending GCash and cash release | Retry the exact payload/UUID. Server applies stock hold/release once. Check original receipt, line snapshots, paper reference and cashier/device. Already-present UUIDs return the existing sale. |
| GCash verification | Replay original confirmation UUID/proof and original sale UUID; compare merchant record/reference/verifier. Original verified time is preserved from the proof. Reused references are flagged and remain pending. Never verify again under an invented reference. |
| Void/refund and cash movements | Replay original UUIDs only after confirming money actually moved. They record effects, never transfer real money again. Compare gross receipts, all float/in/out movements and cash refund journal entries against counted drawers. |
| Fulfillment and physical restock | Replay only documented handover/return evidence, original sale UUID and quantities. Cancellation/refund alone is not a restock. Check pending held items, customer-released items, actual returns and damage. |
| Freeze/transfer/return/write-off | Reconcile source device's complete transaction manifest first, then freeze and replay original operations. Active/lost/legacy source stock is not transferable. Return to warehouse precedes issuing the target's new allocation. Compare physical movement and source/target custody. |
| Lost device, closing counts, quarantine closure/recovery | Preserve quarantine, incident report and original authorization end. Replacing a credential waits for expiry, rotates its secret and allows recovery of **original** records only; no stock is reissued. Recovered counts never create warehouse stock. |
| Paper ranges/entries and shift close | Restore the unique cashier prefixes/ranges, original paper reference and original UUID entries. Resolve payment holds and stock/cash discrepancies before normal closure. Check counted cash and original signed closing sheets. |

The server's administrator `/api/operations` export contains operation UUIDs, actor, canonical payload, original path/result and commit time for cross-checking. Local operation recovery files include proofs returned to the operator. If either a necessary operation payload, dependency identity, stock movement evidence, original signing key or device credentials is missing, **keep that allocation quarantined and stop automatic replay**. A trained administrator must resolve it against merchant evidence and physical counts with a documented incident. The system does not silently infer missing transfers or reissue “remaining” units from an old snapshot.

After every device and every supported operation is accounted for: verify SQL again, compare stock by warehouse/grant/held-order/released/written-off account, compare cash and GCash to independent records, run a fresh independent backup, obtain named primary/deputy sign-off, then “Finish reconciled recovery” on each device. Issue fresh physical allocations before reopening. Keep the old primary and all recovery evidence fenced and preserved.

## Honest exposure and tests

Local queues and operation records on one device are not independent backups. A 15-minute schedule allows up to 15 minutes of acknowledged server commits to be absent from the latest successful snapshot under normal conditions; unplugged media, failed jobs or a stopped server can extend that interval indefinitely. Device copies/exports may reduce the loss but do not guarantee reconstruction. An offline lost device can lose all of its not-yet-exported sales. CSV is a report, **not** a complete database/configuration/credentials recovery backup.

Automated tests use disposable/staged databases, never restore over the running event database. They exercise stock reservations, idempotent/conflicting operations, stale transfers, wrong-device access, lost quarantine, payment holds, fulfillment, explicit restock limits, cash reconciliation, unique paper references, consistent backup verification, visible failure state, older-snapshot sale/refund replay and signed original-grant recovery. Browser tests cover two cashiers, offline restart/response loss, two-tab synchronization and competing local allocation consumption/freeze. Physical spare-machine restoration, actual independent external/network media failure, trusted HTTPS on a second physical device and full organizational rehearsal remain operator acceptance tests; none is claimed complete here.
