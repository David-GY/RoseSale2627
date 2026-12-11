# Venue two-device failure drill

**Not executed here.** Use this on the actual supported devices before event sign-off. Run against a separate practice installation with marked practice stock and payment evidence. Never erase production browser data, restore over production, test refunds against real customers, or disable browser security.

Record date, operator names, primary/deputy administrator, device models/OS/browser versions, router, HTTPS hostname, certificate issuer, server build hashes from `acceptance-results.json`, backup destination, and every pass/fail/not-tested result. Keep screenshots and the original UUID/receipt checklist in protected organizational custody.

## Prepare

1. Start the practice server from a new nonsynchronized local data directory. Follow [offline-operations.md](offline-operations.md) for trusted local HTTPS: stable router DNS, Caddy/organization-managed certificate, and trusted root on **both** devices. Verify the actual hostname has a valid certificate and `window.isSecureContext === true`. The second device must use the venue hostname, not the laptop's localhost. Do not proceed past a certificate warning.
2. Use separate ordinary browser profiles/devices A and B, never private browsing or copied profiles. Assign different registered cashier IDs and a separate named administrator. Initialize both online and record their storage-persistence messages. Test persistence denial as a separate case if available; approval is browser-controlled.
3. Use rehearsal prices: rose ₱80, tote ₱150, card ₱20. Administrator physically receives/counts stock, reserves A: 10 roses, 5 totes, 10 cards; B: the same quantities. Record warehouse balances **after** allocations. Open each cashier's device-bound shift. Administrator records ₱500 opening float for each drawer through Cash movement. Reload online; verify cached prices, stock and eight-hour expiry. Assign distinct numbered practice paper ranges to A and B.
4. Back up to encrypted independent media and verify the snapshot. Confirm destination independence physically, not merely a second directory. Record the snapshot time; retain SQL snapshot, manifest, recovery ZIP and protected signing credentials. Confirm primary/deputy can access recovery instructions.

## Sell, disconnect, restart, recover

5. Start A and B together. A records two roses, exact cash ₱160, and records actual handover. B disconnects from Wi-Fi/the server route **before** checkout, records one card, exact cash ₱20 and handover, then one tote as **pending GCash**. Record all three UUIDs. A should receive a server-confirmed receipt; B should show two locally saved, awaiting-upload records. Pending GCash must say hold goods and contribute no verified revenue.
6. Fully close B's browser application and reopen it while still disconnected. Open the same venue URL. The cached app and both original finalized records must exist, with unchanged UUIDs/items/amounts. Do not count a successful reload of a still-open tab as this test. Confirm draft carts are separate from those records.
7. Disconnect A, record one additional rose for ₱80 cash and handover, and write down its locally saved UUID. Stop and restart the **server process** using the same practice data directory while A remains disconnected. Verify the earlier committed receipt remains. Reload A offline; its one pending sale must remain. Process restart is not a power-failure test.
8. With B still holding its pending records, expire its practice session through the browser's cookie controls only; do not clear IndexedDB, cache, or site data. Reconnect B and press Sync: authentication must pause upload and retain both records. Attempt another cashier ID: switching must be blocked. Sign in as the original ID and Sync. Both records must upload with original cashier/device attribution.
9. Reconnect A and press Sync repeatedly, then open a second tab and press Sync there too. Expect one receipt per original UUID. A router interruption during upload can make the outcome uncertain: after reconnect, search the **existing UUID** and retry it. Never enter a replacement sale. Do not mark “committed response lost” passed unless server evidence confirms commit before delivery failed. The deterministic, already executed version is `python tests/offline_browser.py`, which asserts HTTP 200 upstream before aborting delivery; a manual timing attempt that misses this point is **not tested** for that scenario.
10. Reconcile the core four sales before any further probes:

| Expected | A | B |
| --- | ---: | ---: |
| Distinct sales / receipt UUIDs | 2 | 2 |
| Cash receipts | ₱240 | ₱20 |
| Expected drawer, including float | ₱740 | ₱520 |
| Pending GCash | ₱0 | ₱150 |
| Verified GCash | ₱0 | ₱0 |
| Remaining rose allocation | 7 | 10 |
| Remaining tote allocation | 5 | 4 (one held for pending order) |
| Remaining card allocation | 10 | 9 |

There must be exactly four SQL sales overall, no negative grant balances and no extra financial/stock effect from retries. Three cash sales record handover; the tote remains held until verified and explicitly fulfilled.

## Payment, correction, stock and update checks

11. As a cashier, attempt GCash verification, refund and stock receipt through the UI/API using the proper cashier session. Expect server denial; hiding an administrator control alone is insufficient. Named administrator independently checks practice merchant evidence, records reference/verifier/time for the tote, then records its actual release. Pending becomes zero; verified GCash becomes ₱150. A second pending order using that same nonempty reference must remain pending and be flagged for review; run this as a separate additional scenario and account for its held stock.
12. On the core four-sale dataset, refund A's original two-rose ₱160 sale, actually return the cash, and record that only **one** rose physically returned. Record one explicit restock. Void B's ₱20 card sale, actually return the cash, then record one explicit card restock. Before the explicit restocks, warehouse stock must not increase. After them, warehouse increases by one rose and one card relative to step 3; original grant balances stay consumed. Final drawer expectations: A ₱580, B ₱500; verified GCash ₱150, pending zero. A rose allocation remains 7, with two customer-released roses net of the physical return. Preserve all four sale UUIDs and audit actions; refunds/voids do not delete them.
13. In a separate practice allocation with five roses, prepare competing three-rose carts in two tabs of the same profile and try to finalize simultaneously offline. At most one can commit; total consumption must never exceed five. Record whether UI locking prevented the race or an atomic local rejection occurred. A second physical device logging in as the same cashier must not fetch/reuse the first device's grant. Do not copy its device secret/profile to make this test work. A transfer must require original-device sync/freeze, acknowledged manifest, physical count and online server confirmation; active/unsynced stock must be refused.
14. With a new practice pending sale, stage the next service-worker release in the **practice** deployment. It must wait without reloading checkout. Close all app tabs only after local completion, reopen offline and verify the same record; reconnect and sync once. Do not clear site data to activate an update. Test future database-version migrations with a pending-data fixture before release; this acceptance patch did not change the DB version.
15. Export pending sale/operation recovery files to encrypted independent media. On the practice restore flow below, import under the original cashier/installation twice: same original IDs, one effect. A file with changed payload under an existing ID, wrong identity, negative/fractional quantity or inconsistent total must be rejected/retained for review, with no partial file import. Keep files sensitive; do not send them to the public sample.
16. On a separate expendable practice profile, test unavailable local storage and actual quota exhaustion if supported. The cashier must not receive “Saved” for a failed transaction; use the assigned numbered paper book. Record original cashier, receipt range/number, payment status, items, prices and incident. Later entry uses that original reference exactly once. Do not silently treat an injected exception as a real quota/eviction test.

## Restore and operational failures

17. Perform [recovery.md](recovery.md)'s restore-to-spare procedure on a **different physical machine** and independent backup media. Fence the old primary before redirecting the original hostname; preserve installation ID and signing key. Use a new spare data directory, restore the closed snapshot and bundled schema/config/assets, and verify a separate staged copy:

```powershell
.\.venv\Scripts\python -m flask --app app verify-backup E:\RoseSaleProtectedBackups\drill.sqlite
.\.venv\Scripts\python -m flask --app app readiness
```

Set environment variables for the isolated spare before running its commands. `verify-backup` refuses the configured active database. Do not point a restore or init command at production. Compare money, UUIDs, payment verification/refund actions, opening allocations, remaining/held/released/returned/written-off stock and operation history with the protected checklist. An older backup must be reconciled with retained device records and all supported operations using original IDs and signed dependency proofs; repeat replay and verify no second effect. Missing evidence means quarantine/stop, not automatic reallocation. Demonstrate administrator access recovery from the named roster as described in the recovery guide.
18. Rehearse router restart and controlled server/device power interruption with **practice** records only. Record exact records saved locally versus server-confirmed before interruption, then compare after restart. These tests can lose data and require independent paper/evidence first. Rehearse a missing/unplugged backup destination and its visible failure/overdue status. A lost offline device must leave its allocation quarantined; no automatic replacement stock.

## Performance and sign-off

Measure at least 30 ordinary checkouts per physical browser, including simultaneous activity. Use browser performance timestamps for click-to-next-frame, click-to-local-dialog and click-to-validated acknowledgement, following the instrumentation in `tests/acceptance_run.py`; save only timings, not device credentials. Record sample count, median, nearest-rank p95, maximum, viewport, network and storage-persistence result. Capture touch/keyboard errors with a human operator. If remote developer tools/instrumentation are unavailable, document that timing check as not tested rather than inferring sub-second results from observation.

Targets: cart approximately <100 ms, local save <500 ms, healthy venue-LAN server confirmation <1 second. Targets are not guarantees. Repeat the documented 2,000-sale/four-client margin test on staging hardware if event staffing/forecast exceeds this pass's two-cashier/2,000-sale assumption. Include an event-duration soak; the automated short burst did not test sustained thermal/storage behavior.

Close by syncing every device, resolving pending payments/holds, counting cash and stock, recording discrepancies, making and verifying an independent closing backup, and having named primary/deputy sign the evidence sheet. Any failed or untested required physical/recovery gate prevents event-ready sign-off. Keep numbered paper ranges available throughout.
