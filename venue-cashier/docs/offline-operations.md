# Current stock/recovery policy

Current measured acceptance and test boundaries: [acceptance.md](acceptance.md). Its 23 October 2026 results supersede the historical test counts and untested-process-restart statement below. Actual venue HTTPS and devices still require rehearsal.

[Operations](operations.md) and [disaster recovery](recovery.md) supersede earlier operator-managed-only allocation and sales-only recovery descriptions below. Allocations are now centrally reserved and device-bound; IndexedDB upgrade 2 preserves records and adds operation recovery.

# Offline operation and recovery

First-time setup requires connectivity to the **local event server** over trusted HTTPS. The public Vercel sample explicitly cannot issue offline grants or acknowledge durable event sales. These changes are for the local authoritative SQLite deployment; do not use the sample for event money.

Run `python -m flask --app app init-db` before restarting to add the additive `offline_grants` table. Back up first. Existing records and UUIDs remain unchanged.

## Initialize each device

1. Configure trusted HTTPS as below. Use the same hostname throughout the event.
2. Sign in, open a shift, and have an administrator physically reserve stock for it. Under Products / Authorize offline stock allocation, enter the shift ID and a JSON map of product IDs to reserved quantities, for example `{"1":10,"2":5}`. Product IDs are returned by `/api/catalog`. Never allocate the same physical units to multiple shifts. This is an operator-managed allocation, not a global warehouse stock ledger.
3. Reload the cashier online to cache the grant, frozen catalog and shell. Grant issuance requires administrator authorization; eight hours from issuance is the maximum offline window. A grant is tied to the original cashier, shift and device. New finalized checkouts require an unexpired grant even while online, so a subsequent failed upload can be recovered safely.
4. Confirm the storage-persistence message. A browser may decline persistence; this is displayed, and browser eviction remains a risk. Test offline reload before accepting money. Never use private/incognito mode for event operation.

The device clock must be accurate. Offline expiry is checked on-device and the recorded timestamp is checked against the server grant window on upload. No software on a disconnected browser can enforce trusted time against deliberate device-clock manipulation. Do not change the clock during an authorized shift. Grants cannot be remotely revoked on a disconnected device; their maximum exposure is eight hours. Upload of records made within the window remains possible after expiry or shift closure, under the original authenticated identity.

## Transaction states

Draft carts are separate IndexedDB records. Finalization writes the immutable complete payload, item snapshots and outbox entry in **one strict-durability IndexedDB transaction**, and removes the draft in that same transaction. Only its `complete` event permits “Saved on this device.” Saving errors leave the cart for retry and direct the cashier to paper.

The queue retries the same UUID; a timeout is uncertain. Database idempotency is the final defense against duplicates. “Confirmed by server” requires a durable server response matching UUID, original cashier/device, total, full submitted payload, receipt reference and synchronization status. The acknowledged payload and receipt remain in IndexedDB. Retention is **at least 30 days; currently records are kept indefinitely**, with no automatic purge. Browser data clearing and eviction are outside application control.

The open app retries with exponential delay capped at five minutes plus jitter, checks due work every 15 seconds, and provides manual Sync. Reconnect and opening the app also trigger work. No background-sync or closed-app execution is assumed. Web Locks permit only one synchronization worker per origin. Allocation consumption is checked atomically with local finalization; the server also checks and consumes the grant allocation within its sale transaction. Imported copies still face server quota and UUID constraints.

Authentication failures pause uploads for the original cashier without clearing records. Refreshing authentication updates the CSRF token. Login/logout controls block identity switching while unconfirmed records exist; signing back in as the original student ID is allowed. Student-ID-only sign-in is still not proof of identity: trusted physical operators are required. Offline grant metadata is not a password. Cached UI is accessible to someone with access to the same unlocked browser profile, within the bounded grant window.

Validation/UUID/stock conflicts are retained as Needs attention; they are not rewritten or silently dropped. Correction workflow: export the original, search its UUID on the server, and have an administrator record a reasoned void/refund if it exists. Record any replacement as a new transaction only after that reconciliation, and include the original UUID in the reversal reason. For a server-rejected sale with no committed receipt, use the numbered paper incident record to document the original and its separately recorded correction. Never automatically create a replacement for an uncertain sale.

## Recovery files and paper fallback

Export recovery files explicitly from the cashier. They contain payment details, original attribution and item snapshots; protect them as sensitive data. Save to an encrypted operator-controlled USB or managed drive, verify the file can be read, and do not send it through public chats or upload it to the sample site. Import only trusted files under the original cashier at the original server installation. Reimport preserves existing UUIDs, rejects differing duplicate payloads atomically, and requires server validation before acknowledging newly imported copies. Recovery files are not encrypted by the app; access control/encryption is the operator's responsibility.

If IndexedDB, trusted HTTPS, service workers or Web Locks are unavailable, or a local write fails, **stop electronic collection and use the numbered paper receipt book**. Record sequential paper receipt number, cashier student ID, time, items, quantities, prices, payment method, cash/change or pending GCash reference and reason for fallback. Keep an independent paper tally. Administrator enters these later with the paper reference in the incident log and checks duplicates before any electronic sale entry. Paper receipts are not automatically ingested.

**Losing, damaging, wiping or having an offline device stolen before upload or an independently verified export can permanently lose its sales.** IndexedDB is not an independent backup. Persistent storage is a browser request, not a hardware durability promise. Schedule recovery exports during prolonged outages and keep paper totals.

## Practical trusted HTTPS on the venue LAN

Use a stable hostname such as `rose-sale.home.arpa` mapped by the venue router's local DNS to the laptop's reserved LAN IP. Run Waitress on `127.0.0.1:8080` and a local Caddy reverse proxy on port 443:

```text
rose-sale.home.arpa {
    tls internal
    reverse_proxy 127.0.0.1:8080
}
```

Set `ROSE_HTTPS=1` on the Python server. Install Caddy's generated **root certificate only** as a trusted certificate authority on every cashier device (including the OS/browser trust store where applicable). Keep the CA private key on the laptop; do not distribute it. On Windows use the certificate management UI to import the root into Trusted Root Certification Authorities. iOS also requires enabling full trust for the installed root; Android/browser behavior varies and must be rehearsed. Operator may instead supply an organization-managed trusted certificate and local DNS setup. Open firewall port 443 only on the private venue network.

Do not proceed past certificate warnings and never disable browser security. The second device must show a valid HTTPS connection and `window.isSecureContext === true`. A plain LAN IP over HTTP does not qualify just because the server laptop uses localhost.

Physical-device acceptance checklist (operator must perform): on a second tablet/laptop initialize and authorize, disconnect router access, reload, record two sales, fully restart the browser, verify queue and snapshots, reconnect and reauthenticate, confirm exactly two server receipts, test printing, export/reimport recovery twice, and repeat with a staged service-worker update. Check both storage-persistence granted and denied devices where available. This environment has no second physical device or trusted venue certificate available, so these checks are **not claimed as completed**.

## Updates and validation

The service worker does not call `skipWaiting`, force reload or delete old shell caches. Close app tabs only after local saves complete to activate a new worker. For a release that changes shell assets, bump the shell cache version in both `static/sw.js` and shell initialization in `static/app.js`. IndexedDB version 1 has additive stores; future upgrades must preserve sales and queue stores, and require migration tests against a pending-data fixture. Do not clear site data to install an update.

Automated: `pytest` (35 passing); `python tests/offline_browser.py` verifies network loss before submission, offline cached reopening, browser restart with pending payload, original-cashier reauthentication, lost committed response, repeated clicks, two-tab retries, one server sale, unchanged submitted payload, retained acknowledged copy and injected local-write failure. A changed service worker is staged while a sale is pending; the test verifies it waits and the pending record survives activation/browser restart. Tests run in Chromium on localhost, which is a secure-context exception; this does not validate LAN HTTPS. No physical power-loss/disk-durability, actual quota exhaustion, database-version migration, physical second-device or server-process-kill test has been completed. Those are remaining release gates for claiming production-ready offline reliability.
