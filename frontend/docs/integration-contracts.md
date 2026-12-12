# VeriClaim data and Python integration

## Supabase and account access

For a new development project, apply the [intake migration](../../supabase/migrations/202612100001_vericlaim_intake.sql) and the [policy-contract migration](../../supabase/migrations/202612110001_vericlaim_policy_contracts.sql) in order, then run the [seed SQL](../../supabase/seed.sql). In a project that already has the intake migration and seed, apply the policy-contract migration only. The seed contains four supplied synthetic policy rows and one normalized demo policy. The new migration loads the canonical synthetic contract and adds the policy-document evidence category. Create an email-and-password test investigator in Supabase Auth. The signup trigger makes the investigator profile and the intake migration backfills profiles for existing users.

Configure the frontend with the project URL and a publishable or anonymous key using the names in [the environment template](../.env.example). Keep backend credentials in a server-only environment. Two independent users can import the same official reference without collision because the uniqueness constraint includes the owner UUID.

| Table | Key | Purpose |
| --- | --- | --- |
| `profiles` | Auth user UUID | Display name and reserved role. Browser sessions can edit their own display name. |
| `policies` | Policy ID | Read-only synthetic policy catalog with coverage, dates, deductible, and a contract reference. |
| `policy_contracts` | Contract reference | Catalog document bytes with a generated size and SHA-256. Authenticated investigators can read the synthetic reference document. |
| `claims` | Internal claim UUID | Owns the public claim reference, requested policy ID, authoritative policy relation, incident fields, original JSON, editable draft fields, warnings, and submission timestamps. |
| `attachments` | Attachment UUID | Associates private objects with claims. Records actual extension and MIME, browser-declared MIME, category, original filename/reference, size, checksum, and upload state. |
| `investigations` | Internal claim UUID | Backend-produced processing timeline and result. Investigators have read access to their own claim's record. |

Row-level security scopes claims, attachments, and investigation records to the authenticated owner. The policy catalog is shared across investigators as synthetic reference data. Browser users cannot write policies or investigation results. The migration adds `investigations` to the Supabase Realtime publication when the publication is present and is not already publishing all tables.

## Attachment and claim lifecycle

1. Save a draft before uploading. Keep the user-entered policy ID in `requested_policy_id` and set `policy_id` to the verified catalog key when found.
2. Reserve attachment metadata as `pending`, using `{user_uuid}/{claim_uuid}/{category}/{attachment_uuid}.{extension}` in the private `claim-attachments` bucket. The initial category occupies a path segment. If the business category changes afterward, the object retains its path.
3. Upload to the reserved path and mark the row `uploaded` after success. The database checks the storage object's recorded size and media type against the reservation before permitting this transition. A failed attempt can be retried or removed. The database and bucket enforce a 20 MiB file limit, and each claim can hold 20 attachment rows.
4. To remove a draft attachment, mark it `deleting`, remove the object through the Storage API, then delete the metadata. A halfway removal leaves a recoverable `deleting` record. The same sequence handles stale pending or failed items. A future scheduled cleanup can operate with a server credential and the Storage API after checking the row is still an abandoned draft item. Leave pending uploads from active sessions alone.
5. Call `submit_claim(p_claim_id, p_expected_updated_at)` with the internal UUID and latest draft timestamp. The function locks the claim, verifies the draft revision, validates required columns and backing objects, records a missing estimate warning when applicable, and returns the submitted row. A request retried for the same claim returns the existing submission. Missing evidence can accompany a valid submission. An incomplete upload must be retried or removed before final submission.

Use an authenticated Storage download or a short-lived signed URL for access. Storage ownership and bucket policies verify the reservation. Browser-side format detection provides useful evidence metadata. A trusted ingestion worker should independently verify bytes, size, and hash before dispatching a file to a parser or model. In particular, SVGs should remain non-executable and any future XML processor should disable external resource resolution. [Supabase Storage access control](https://supabase.com/docs/guides/storage/security/access-control) · [Storage schema and API guidance](https://supabase.com/docs/guides/storage/schema/design)

## Version 1.1 claim package

The frontend normalizes the numbered claim format and the separate demo with its embedded policy. The full selected import object, including any extra fields, is stored on the claim and included in the package. Manually entered cases use a null original payload. Imported paths are attachment references that an investigator can associate with uploaded files. Use the validated package generated by [`buildClaimPackage`](../src/domain.ts) as the Python input.

| Field or section | Python consumer meaning |
| --- | --- |
| `schema_version`, `claim_uuid`, `claim_id` | Contract version, internal lookup UUID, and readable case reference. |
| `submission_status`, `declared_at` | Process submitted packages. Draft previews can contain nulls or incomplete incident fields. |
| `domain`, `incident`, `estimated_amount_eur`, `currency`, `reported_by` | Normalized source declaration. The top-level amount is included for compatibility with the numbered fixtures. |
| `original_payload` | Original imported case object with extra fields, or null for manual intake. |
| `policy_id`, `policy` | The catalog identifier and fetched policy record, including its contract reference. |
| `policy_contract` | Catalog document reference, filename, media type, size, and SHA-256. A portable ZIP has a relative `catalog/` path for the document. |
| `attachments[]` | Uploaded files with `attachment_id`, `category`, `mime_type`, `file_extension`, `file_size`, `sha256`, `storage_provider`, `storage_bucket`, and `storage_path`. The compatibility `path` refers to the same stored object. `original_reference` preserves the reported attachment reference. |
| `missing_evidence`, `validation_warnings` | Missing repair estimate, unresolved imported attachment references, and intake warnings. |

In the browser demo, case uploads live in IndexedDB and the sample cases use bundled files. **Download claim package** exports a portable ZIP containing the root `claim.json`, originals under `attachments/`, and the linked catalog contract under `catalog/` when applicable. The generated JSON alone includes locators and contract metadata. Uploaded policy documents are claim evidence with category `policy_document`. The catalog contract is the document retrieved by the linked policy's `contract_ref`.

The organizer's [EvidenceStore schema](https://github.com/BendaoudHamza/HackShield-Graduate-Hackathon-2026-Data-AI-Challenge/blob/main/contracts/evidence-store.schema.json) describes a later investigation output. The intake package is the input to that later work.

## Retrieve a case from Python

Install the PDF parser from the repository root.

```powershell
python -m pip install -r backend/requirements.txt
```

For Supabase, set `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` in the shell. The reader also accepts the legacy anonymous key under `SUPABASE_ANON_KEY`. The browser has its own matching `VITE_` settings in `frontend/.env.local`. Use the same project for both. The Python command prompts for an investigator account, or accepts an investigator JWT from `SUPABASE_ACCESS_TOKEN`.

```powershell
python -m backend.inspect_claim --claim-id CLM-TEAMACE-001
python -m backend.inspect_claim --claim-id 11111111-1111-4111-8111-111111111111
python -m backend.inspect_claim --zip path/to/claim-package.zip
```

The live reader uses the signed-in investigator's token for every database query and private Storage download. It loads the submitted claim, follows the linked policy and catalog contract, then downloads the originals. The readable reference is unique in an investigator's account. The internal UUID is the stable identifier for processing. The Python functions `read_supabase` and `read_zip` both return a case manifest and the verified file bytes. The ZIP reader also accepts v1.0 packages from earlier exports.

The inspector reports an attachment's category, independently verified format, SHA-256 status, and route. A vehicle raster goes to YOLO. A raster estimate, declaration, or policy document goes to OCR. For PDFs, the reader checks the text layer per page and reports direct extraction, OCR, or both for a mixed document. TXT and JSON go to their direct readers. Files without an original checksum surface for manual review. The command prints the routing decision. A later worker can use the returned bytes to run the processors.

To verify a live project, sign in to the browser as the test investigator and submit a synthetic case with a car PNG and an estimate PNG. Set the categories to **Vehicle photo** and **Repair estimate**. Refresh or close the app, then run the Python command using the submitted claim's ID. Confirm both hashes pass and the routes show `yolo` and `ocr`. Repeat with the ZIP for the portable test. For the ownership check, sign in as a different development investigator and run the same ID. The case should be unavailable.

## Future investigation handoff

The frontend reads an authorized `investigations` row. A later worker can use the verified input, validate its results, and write that row through a trusted backend connection. The project currently exposes a Python command and library for retrieval.

- `status` supports `queued`, `processing`, `completed`, `failed`, and `requires_review`.
- Each `steps[]` item has an `id` from the stage list in [`investigations.ts`](../src/investigations.ts) and a `status`. It can also include `started_at`, `completed_at`, `duration_ms`, `message`, and `output_reference`. A stage additionally supports `pending` and `skipped`.
- `result` starts as `null`. A completed result can include the coverage decision, route, fraud risk, nullable `fraud_score`, explanations, evidence citations, eligible amount, deductible, and processing time. Optional arrays carry document fields, damage findings, comparisons, fraud signals, policy clauses, and evidence. Use normalized `[x, y, width, height]` for a damage box referenced by `attachment_id`. The frontend schema defines each field.
- Use the stored `attachment_id` for evidence attached to a file. Send validated `evidence_id` values so citations and related findings can link back to their supporting evidence. Keep result artifacts in authorized storage and use stable references.

## SQL verification

The offline PostgreSQL test loads both migrations and the seed against small Auth and Storage metadata shims. It exercises two-user RLS, private object lookup, attachment checks, the contract catalog, idempotent submission, missing evidence, and backend-owned investigation records. The HTTP upload and signing services, real Auth sessions, and Realtime delivery need a separate run against a configured Supabase project.

Run the SQL test from the repository root in PowerShell.

```powershell
$vericlaimSqlRuntime = Join-Path ([System.IO.Path]::GetTempPath()) 'vericlaim-sql-test'
npm.cmd install --prefix $vericlaimSqlRuntime --no-package-lock @electric-sql/pglite@0.6.3
node supabase/tests/verify.mjs $vericlaimSqlRuntime
```
