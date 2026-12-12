# Verify document extraction

## Supabase setup

Apply the evidence migrations to the same project used by the frontend. An existing VeriClaim project with the intake schema and the sample catalog starts at migration `202612110002_vericlaim_evidence.sql`, then runs `202612110003_vericlaim_publish_evidence.sql` and `202612110004_vericlaim_evidence_jobs.sql`. The SQL Editor opens one query at a time. If you use the Supabase CLI, apply migrations from the linked checkout and check the recorded migration history first.

The shared NOVA project is configured in `frontend/.env`. To use a different project, copy `frontend/.env.example` to `frontend/.env.local` and set `VITE_SUPABASE_URL` and `VITE_SUPABASE_PUBLISHABLE_KEY`. Sign in with an investigator account to reopen that account's saved evidence, including cases processed by a worker on another machine.

To process new claims from this checkout, set `SUPABASE_URL` and the server-only `SUPABASE_SECRET_KEY` in the ignored repository-root `.env`. Set up Python 3.12 once from the repository root. PaddleOCR downloads its pretrained models the first time it reads a document.

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt -r backend/requirements-ocr.txt
.\.venv\Scripts\python.exe -m backend.generate_ocr_demo
```

On macOS and Linux, use `python3.12 -m venv .venv` and run `.venv/bin/python`. After setup, use one terminal.

```powershell
cd frontend
npm.cmd ci
npm.cmd run dev
```

In live mode, Vite starts the Python worker and prints its status in the same terminal. Stop Vite with Ctrl+C. The worker finishes its current claim and stops accepting new jobs. If the worker is already running for the project somewhere else, developers can start only the UI by setting `VERICLAIM_SKIP_OCR=1`. Set `VERICLAIM_OCR_PYTHON` if your Python environment is outside the repository.

Open the URL printed by Vite. Sign in, choose **New claim**, enter the synthetic incident date `2026-11-17`, name a collision and add the claimed amount of `1850`. Look up `POL-SYN-AUTO-001`. In **Supporting evidence**, choose your generated files from `data/raw/ocr-smoke`, set each category, and click **Upload files**. Once both show **Stored**, continue and click **Submit claim**. The UUID is at the end of the claim URL. Reopen the claim and look under **Evidence explorer** for **Evidence saved**, **EvidenceStore JSON**, and **Document readers**.

| Files and categories | Expected evidence |
| --- | --- |
| `accident-declaration.png` as **Accident declaration** and `repair-estimate-1850.png` as **Repair estimate** | PaddleOCR reads €1,850 from each source. The declaration amount and estimate total have different attachment and evidence IDs. |
| Same declaration and `repair-estimate-2150.png` as **Repair estimate** | €1,850 from the declaration and €2,150 from the estimate's **Total TTC** line. |
| `accident-declaration-scan.pdf` and `repair-estimate-text.pdf` with the same categories, plus `vehicle-photo.png` as **Vehicle photo** | PaddleOCR reads the scanned page, the estimate uses direct PDF text, and the vehicle image shows **Vision pending**. |
| Same PNG declaration and `repair-estimate-unreadable.png` as **Repair estimate** | The declaration evidence remains available. The estimate has an issue and no extracted total. |

The documented vehicle fixture is a synthetic illustration for testing the route. Its original upload remains available for the vision worker through the claim's attachment ID and Storage path.

To process only a known synthetic claim, use its URL UUID with the one-shot command below. Running it again after completion should print `No queued extraction.`

```powershell
python -m backend.evidence_worker --once --claim-id <claim-uuid>
```

For an automated run, stop any existing worker for the test project, set `VERICLAIM_TEST_EMAIL` and `VERICLAIM_TEST_PASSWORD` in the test shell for a dedicated investigator account and run `npx.cmd playwright test --config playwright.supabase.config.ts` from `frontend`. The test starts the app with the automatic worker disabled, submits four synthetic claims through the UI, runs the worker once for each UUID, reopens the claims and writes sanitized readback artifacts into the test output directory. It also retries each claim and checks the evidence IDs. `VERICLAIM_TEST_PYTHON` can point to the OCR environment's Python executable.

## Submit to EvidenceStore

| Step | Code and responsibility |
| --- | --- |
| Submit | `frontend/src/Intake.tsx` uses `uploadFiles()` and `submit()`. `frontend/src/store.ts` implements `saveDraft()`, `uploadAttachment()` and `submitClaim()`. Upload reserves attachment metadata, checks the original format and SHA-256, and stores the bytes in the private `claim-attachments` bucket. |
| Queue | `submitClaim()` calls `submit_claim`. Its transaction finalizes the claim. `enqueue_evidence_job()` in migration 004 queues one extraction job for its UUID. |
| Retrieve | `backend/evidence_worker.py` runs `process_next()`. It leases the job and uses `backend/claim_reader.py: read_supabase()` to fetch the case, attachments metadata, linked catalog policy and catalog contract. It downloads document bytes from Storage and checks size, SHA-256 and content type. |
| Route and read | `backend/evidence.py: extract_case_evidence()` selects the handler by attachment purpose and verified format. `backend/estimate.py: read_document_lines()` reads TXT and searchable PDF pages directly. It calls `PaddleReader.lines()` for document images and scanned pages. JSON is parsed directly. |
| Extract | `backend/document_fields.py: extract_document_fields()` and `extract_structured_fields()` standardize fields. `backend/estimate.py: estimate_total()` identifies the quoted total, preferring TTC to any subtotal or tax. |
| Write and verify | `backend/supabase_client.py: SupabaseWorker.complete_evidence_job()` commits the run, observations and reader routes in one transaction. `_read_back_evidence()` compares the committed observations in a fresh request. |
| Display | `frontend/src/ClaimDetails.tsx: ClaimDetails()` polls the job and uses `frontend/src/evidenceRuns.ts: loadEvidenceRun()` and `evidenceJson()` to display the persisted observations and their sources. |

`evidence_jobs` holds the queue, chosen readers and extraction status. `investigation_runs` holds a run and its extraction issues. `evidence` holds its observations. `evidence_links` holds citations between findings and observations when later modules provide them. All attachment foreign keys include the claim ID, so one claim cannot cite another claim's files. The investigator can read their own cases through the app. The server worker publishes the observations using the backend role.

## Evidence JSON

The [organizer's item schema](https://github.com/BendaoudHamza/HackShield-Graduate-Hackathon-2026-Data-AI-Challenge/blob/main/contracts/evidence-store.schema.json) requires `evidence_id`, `source_type`, `claim` and `confidence`. `backend/evidence.py: official_evidence_store()` validates each exported item during extraction. It validates the full payload when fraud and consistency results are available. Both sections have `status: "pending"` during extraction.

`source_type` describes the source in the organizer's vocabulary. `attributes.business_category` separately describes its role, such as `repair_estimate`. `attributes` also carries the typed value, attachment ID, reader, model version, source text and its location. Page and line numbers are one-based. A bounding box is `[x, y, width, height]` as fractions of the image or rendered page, measured from the top left.

PaddleOCR confidence comes from the source line recognizer. A joined line uses the lowest confidence across its component regions. Direct reads use `1` for direct provenance with `confidence_basis: "direct_source"`. The Windows OCR fallback provides no confidence. Its required numeric placeholder is `0` with `confidence_available: false`, and the run records a validation issue. These numbers describe extraction provenance.

## Local ZIP test

Start the app with `npm.cmd run dev -- --mode demo`, upload the fixtures, submit, then click **Download claim package**. Inspect and verify the originals and write the report from the repository root.

```powershell
python -m backend.analyze_claim --zip "C:\path\to\claim.zip"
```

The command verifies the export and archives the case under `data/raw/vericlaim/<claim-uuid>/`. Open its run's `run.json` through **Evidence explorer → Open evidence report**. Local mode also supports `--ocr-engine windows` with an installed French language pack. The local CLI can import separately generated damage observations via `--damage-json` with a verified attachment ID, label, normalized bounding box and optional part, confidence and model version.

Run the local PostgreSQL migration and retry tests with `node supabase/tests/verify.mjs <pglite-directory>`. The directory should have `@electric-sql/pglite` installed. Set `VERICLAIM_SHOW_TEST_EVIDENCE=1` to inspect the synthetic DB readback.
