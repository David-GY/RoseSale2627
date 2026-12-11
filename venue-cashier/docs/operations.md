# Rose Sale: operator card

Use the local event server, not the public sample. Keep this card at each till and a printed copy with the server.

## Before opening

- Record the **named primary organization administrator and deputy**, their student IDs, phone numbers, and who holds server/disk-recovery access. Set `ROSE_ADMIN_CONTACTS` to these names/contact details. Do not use shared administrator identities. Student-ID-only sign-in remains weak identification; restrict physical access to operator devices and the venue network.
- Start the dedicated router, confirm its reserved server IP/local DNS, start the laptop server and trusted HTTPS proxy, then check HTTPS from each cashier device. Keep power connected and sleep disabled. First-time device setup needs connectivity; see [offline setup](offline-operations.md).
- Sign in on each device, enter a unique shift opening reference, and open the shift. A random device credential is kept in IndexedDB. Do not copy browser profiles or reuse device identities on another machine.
- Administrator enters physically received warehouse stock under Products → Stock, cash and backup operations. Use a unique delivery/incident reference. Issue the cashier's physical stock allocation only after assigning those units to that till. Reload the original cashier device to cache its frozen pricing/allocation and confirm offline authorization expires at the expected time. Reserve allocations centrally before selling; do not allocate the same units twice.
- Assign nonoverlapping paper ranges through the administrator form, e.g. `ALEX_2027` numbers 1–500 for one cashier and `BEA_2027` numbers 1–500 for another. The prefixes must be unique across the database. Give each cashier the matching numbered receipt book.
- Administrator records any float through **Cash movement → Opening float**. The cashier opening form still has no float field. Record subsequent cash deposits/withdrawals; never assume money moved between drawers.
- Check stock/backup status. Independent backups and a demonstrated spare-machine restore are **required for the event**, even though they are optional in development. Run `python -m flask --app app readiness`; resolve failures and the manual checklist. A green SQL verification result alone is not proof of an independent backup.

## During selling

- **Draft** is not a sale. Wait for **Saved on this device — awaiting upload** before treating it as electronically recorded. **Confirmed by server** is a separate synchronization acknowledgment. Retained records are not silently deleted.
- Cash can release goods only after receipt of sufficient cash. Check “Cash received and goods handed over” when physically doing so; that release uploads atomically with the sale. If not checked, record release later from its server receipt.
- Offline GCash remains **payment pending — hold goods**. Synchronization does not verify payment. An administrator checks the merchant account, records the unique reference, and then goods release is explicitly recorded. Reused references leave the payment pending and create a review flag; do not override by changing a digit. `/api/sales?pending=1` lists all unverified, uncanceled orders. There is no automatic expiry or stock release.
- A void/refund records the financial action only. The physical units remain held/released until an administrator records an actual restock with quantities and condition. Damaged goods are not saleable warehouse stock. Refund the customer manually and record that return of funds; the app does not transfer GCash.
- On disconnect, continue only within the cached eight-hour grant and physically assigned stock. Watch pending count/age and use Sync when connectivity returns. Session expiry pauses uploads; the same cashier signs in again. Never clear browser data, change identities, or create replacement UUIDs for uncertain sales.

## Failure and transfers

- If local saving fails, the grant expires, or the device has not been initialized, stop electronic collection and use its assigned numbered paper book. Record cashier, timestamp, items/prices, cash/change or pending GCash, and the reason for fallback. Hold unverified GCash goods.
- Later entry uses the **original paper prefix-number** in the checkout field. The server enforces cashier ranges and uniqueness, independently of transaction UUID retries. Retain the original paper; do not create a second sale to “fix” an uncertain upload. Reconcile physical quantities and obtain the appropriate allocation before entering paper transactions.
- To move stock, the **original device** chooses “Stop selling, sync and freeze allocation.” Local freezing and a complete acknowledged UUID manifest are required before server confirmation. Once frozen, it cannot continue to sell that allocation. Administrator records every allocated product’s physical count, then returns/transfers counted remaining units to warehouse, then issues a new immutable allocation to the receiving shift. After the server confirms return to warehouse, physically return those units to the stock custodian. Then confirm the new target allocation online and physically hand the units to that cashier; never sell a promised transfer offline.
- If a device is lost, mark its grant lost immediately. Its balance stays quarantined, not available warehouse stock. Wait for the original grant window to expire before replacing its credential. With the retained queue or a protected recovery file, recover its credential and replay original records under the original cashier. Without those records, money/stock must be reconciled from independent evidence. A closing count does not automatically create warehouse stock. “Close quarantined shift” lets the cashier move to a new device with separately reserved stock while the old stock stays quarantined.

## Closing

1. Stop new selling; release paid goods to their recipients or resolve canceled-order held stock before closing. Sync every device and resolve **Needs attention** and pending GCash. Cancel abandoned pending orders explicitly, then physically restock any items actually returned.
2. Freeze each allocation on its own device. Administrator receives remaining returned units into warehouse, or records missing/damaged quantities as an explicit frozen-allocation write-off. Record closing counts for **every** allocated product, including zero. Investigate discrepancies; ordinary closure rejects counts that differ from the ledger.
3. Count cash. Compare gross receipts minus recorded cash refunds, plus float/in/out movements, with counted cash; confirmed GCash and pending GCash are separate. Close the shift. Cash refunds are charged to the original drawer; if paid from another drawer, record matching cash out/in movements to reconcile the physical drawers.
4. Export retained device recovery records and the administrator's operation journal to protected independent storage. Run and verify the closing SQL backup and recovery bundle. Seal paper books and signed cash/stock sheets with the primary administrator.

## Handover

Primary administrator: **fill name / contact / student ID**. Deputy: **fill name / contact / student ID**. Server and encrypted media custodian: **fill name / contact**. Spare-machine custodian: **fill name / contact**. These must be actual organization people, not this app's sample IDs.

Give the custodians the router/DNS reservation, server startup path and environment, HTTPS configuration/root certificate plan, encrypted backup locations and unlock procedure, latest successful backup/restore report, operator roster, paper ranges, and unresolved incident list. Keep recovery credentials in a controlled password manager or sealed organizational escrow, separate from the unencrypted laptop. Follow [disaster recovery](recovery.md) for a spare. Never reconnect a failed primary after activating a spare without isolating and reconciling it.

**Exposure:** a queue on the only offline device is not an independent backup. Loss, theft, corruption, browser clearing or hardware failure before upload/export can permanently lose records. Scheduled backups lose commits after the last successful snapshot unless device copies, operation journals and paper evidence recover them. A receipt number alone does not reconstruct a payment or physical stock movement.
