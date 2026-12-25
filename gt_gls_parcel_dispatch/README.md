# GLS Parcel Dispatch & Cancellation

Phase 1 supports local preparation on Odoo 20 Community. The addon makes no carrier requests. Ready records local validation only.

## Setup

1. Obtain the exact centrally hosted test and production URLs, German shipper ContactID and enabled destination countries from the authorized GLS contact. Confirm the backend against the profile below.
2. Configure deployment environment variables GT_GLS_DE_TEST_SHIPMENT_URL and GT_GLS_DE_TEST_TRACKING_URL. Use GT_GLS_DE_PRODUCTION_SHIPMENT_URL and GT_GLS_DE_PRODUCTION_TRACKING_URL for production. Leave unapproved services unset. Restart Odoo after changing these variables. One exact URL per service and environment is supported. URLs must be HTTPS on GLS subdomains of gls-group.eu or gls-group.com without ports, userinfo, queries, fragments or encoded paths. A different domain needs security review.
3. Grant GLS Dispatch Operator to inventory staff. GLS Dispatch Manager also allows account configuration and audit access. Configure a German warehouse address and create an account under GLS Dispatch → Configuration. The optional credential reference is the deployment key name GT_GLS_SECRET_ followed by uppercase letters, numbers or underscores. No value is retrieved during this phase. Rotate the reference separately. Create another account to change a used identity.
4. A GLS Manager with standard delivery-method editing rights can associate the account with a fixed or rule-based method. Its delivery product must belong to the same company.
5. On an outgoing delivery, select Prepare GLS Shipment. Odoo's outermost destination packages become separate parcels. Enter measured kg for unknown weights. For loose goods, explicitly confirm a single parcel by entering its weight. Pack all remaining quantities on mixed deliveries. Correct addresses on the original records. Refresh from Delivery retains the previous preparation and creates a new draft. Re-enter manual weights. Mark Ready rechecks the live delivery. Refresh again after changes.

Shipment and parcel names are stable local references. Superseded rows remain in history. No labels, remote booking, cancellation, tracking, retries or network jobs are enabled.

## Phase 2 contract and safeguards

Target Germany-origin centrally hosted ShipIT REST webbackend, PDF only. The requested 5.3.4 processing, tracking and sample pages were unavailable during verification. Official fallback material reviewed on the GLS host:

- [Shipment processing](https://shipit.gls-group.com/documentation/webservices/5_2_5/WS-REST-API/rest_shipment_processing.html)
- [Tracking](https://shipit.gls-group.com/documentation/webservices/5_2_5/WS-REST-API/rest_tracking.html)
- [Request samples](https://shipit.gls-group.com/documentation/webservices/5_2_5/WS-REST-API/rest_web_service_requests_samples.html)
- [Authentication](https://shipit.gls-group.com/documentation/webservices/5_2_5/WS-REST-API/index.html)

The 5.2.5 reference distinguishes HTTP Basic on webbackends from OAuth 2.0 on ShipIT Farm. Farm and local installations are excluded. Confirm the current contract version, authentication provisioning and service URLs before enabling a transport. Confirm shipper and customer identity, allowed lanes, products, weight restrictions, label format, tracking availability, identifier scope and reuse, reference echo, lookup and duplicate behavior, cancellation finality and sandbox credentials. No live account was provided.

Local S/P plus 32 uppercase hexadecimal digits fit the documented 40-character alphanumeric ShipmentReference and ShipmentUnitReference. Neither is an idempotency guarantee. Store TrackID and parcel number as strings. The provisional TrackID guard is per account and environment. Verify the actual backend namespace before any remote data is persisted. Match returned units, identifiers and PDF labels with verified keys, never array order. Ambiguous matches require review. Missing tracking, including during synchronization or end-of-day delay, cannot disprove booking. Cancellation acceptance may require later confirmation.

Revalidate the approved URL at execution. Disable redirects and environment proxies. Require TLS certificate and hostname verification. Resolve all targets, reject non-global and special addresses, enforce approved egress and bind the validated address through connection establishment to prevent DNS rebinding. Apply both timeouts, bounded responses and strict schema validation. Resolve only the authorized account's reference inside the private service. Do not log credentials, headers, raw bodies or recipient payloads.

### Transaction boundary

Before external work, lock and revalidate the current preparation and identity, freeze the request and persist its fingerprint and unique queued operation in the initiating transaction. Only a later worker reading committed rows may execute it. Odoo 20 odoo/addons/base/models/ir_cron.py provides separate job cursors and _commit_progress. Claim under lock, persist running with attempt and start time and commit in the job before HTTP. Use a fresh transaction for the verified outcome. Never commit the interactive stock transaction from the addon. No job is installed yet.

Distinguish local preflight failure with no transmission, definite documented rejection, ambiguous remote effect and verified mapped success. After timeout, mapping ambiguity, crash or abandoned running claim, mark uncertain and require reconciliation before another attempt. Never blindly replay or promise exactly-once effects. Monitoring must resolve outstanding failures explicitly before clearing exception status.

The current carrier remains native. stock.picking.send_to_shipper (including validation or resend), cancel_shipment and tracking URL computation delegate to delivery.carrier.send_shipping, cancel_shipment and get_tracking_link. No GLS provider is registered. Keep all future GLS calls behind the durable operation service. Guard native send/resend against existing or uncertain candidates, prevent shipment-wide cancellation for managed parcels and return only verified tracking links. Limit cancellation, reconciliation and replacement to managers.

### History and security

Precedence is exception, cancellation pending, submission pending, full or partial confirmed cancellation, all delivered, transit, booked, local state. Counters remain independent. Confirmed cancellations leave the active count. Uncertain cancellation counts as pending and exceptional. Replacement links are prohibited until a future verified cancellation workflow can enforce acyclic lineage.

Odoo 20 ir.access applies company restrictions, group permissions and an explicit deny for ordinary access to parcel files. The workflow augments operational access with the underlying stock.picking access domain. Only private inserts use elevated ORM creation after picking authorization and allowlisted value construction. Other elevated reads check protected configuration or existence of history. Attachment linkage requires private, tokenless binary PDF ownership by that parcel and company. Future operational printing must recheck the picking, company, verified booking, current label and cancellation state. Block requested, pending, uncertain and confirmed cancellation. Separately authorize and audit manager access to historical files. Do not create public URLs.

[Schedule Demo](mailto:patelyash.gokul@gmail.com?subject=Schedule%20Demo%20-%20GLS%20Parcel%20Dispatch%20%26%20Cancellation) is the future contact link. The [vendor guidelines](https://apps.odoo.com/apps/vendor-guidelines) describe live_test_url for a demo instance. The manifest uses support for the contact address and leaves live_test_url unset.
