# VeriClaim frontend architecture

## Repository audit

At the start of implementation, the local workspace held an empty Git repository on `master` with no commits, remote, or application source. The organizers’ public repository was the available source of project context. Its README, brief, architecture, datasets, evaluation, evaluator guide, submission checklist, Word project sheet, and EvidenceStore contract describe the full challenge. The starter assets we use contain synthetic inputs and evaluation expectations. The starter does not establish a live Supabase connection, a Python service URL, or a configured team fork in this workspace. [Official repository](https://github.com/BendaoudHamza/HackShield-Graduate-Hackathon-2026-Data-AI-Challenge)

- The numbered dataset links each claim to a policy by `policy_id`. Its attachments are relative path strings. The standalone `CLM-DEMO-001` form stores its policy inline and has typed attachment objects. Policy effective dates are absent from that inline record.
- The standalone form declares a PDF attachment whose filename ends in `.txt`. We preserve that declaration in the original JSON and record the uploaded file’s detected format separately.
- The supplied expected results are test and demonstration fixtures. A new submission stays at “Awaiting investigation” until an investigation record exists.
- VehiDE is a separate photo dataset. This development phase collects and presents files for the future processing team.

[Numbered claims](https://github.com/BendaoudHamza/HackShield-Graduate-Hackathon-2026-Data-AI-Challenge/blob/main/data/synthetic-dataset/claims.json) · [Standalone claim](https://github.com/BendaoudHamza/HackShield-Graduate-Hackathon-2026-Data-AI-Challenge/blob/main/data/sample-claim/claim.json) · [Expected results](https://github.com/BendaoudHamza/HackShield-Graduate-Hackathon-2026-Data-AI-Challenge/blob/main/data/synthetic-dataset/expected-results.json)

## Implementation and data flow

1. **P0 intake.** React Router mounts the four-step form for a new claim or saved draft. A controlled form keeps imported values, attachment references, and draft updates synchronized. Zod validates the normalization and export boundaries. The investigator chooses binaries through the file picker or drop zone. Imported paths remain references.
2. **P0 storage.** A shared service persists the claim, reserves attachment metadata, stores document bytes, verifies the upload state, and finalizes the claim. Supabase uses authenticated, owner-scoped tables and private object storage. The isolated demo uses IndexedDB transactions. A partial Supabase configuration reports an error in place.
3. **P0 retrieval and handoff.** The workspace reloads the stored claim, downloads authorized attachments, and exports a validated package. JSON preserves storage locators. The ZIP additionally contains `claim.json` and each binary with a relative `attachments/` path consumed outside the browser.
4. **P1 investigation.** The dashboard and search show actual records for the selected mode. The responsive workspace brings claim and policy data, document previews, and results together. A backend-owned investigation record can feed progress, source-linked evidence, damage boxes, and recommendations. Demo samples use explicitly marked organizer outcomes.
5. **P2 extensions.** Advanced analytics, notifications, and extended settings are optional after live Supabase verification and Python integration.

Navigation includes Dashboard, All claims, New claim, Drafts, Investigations, and Human review. Each claim has Workspace, Progress, and Developer view tabs. The frontend uses React, strict TypeScript, Vite, Tailwind, shadcn-style button primitives, and Lucide. The current workflow needs no separate global state library. [Data lifecycle and database structure](integration-contracts.md)

## Verification boundaries

The browser demo runs against real IndexedDB and exercises persistence across reloads. The SQL smoke test runs the migration in PostgreSQL with Auth and Storage metadata shims, covering database permissions and consistency. Live Supabase sign-in, storage transport, and Realtime delivery require a configured project. The Python endpoint and actual investigation processing belong to the future service. PDF.js renders pages to a canvas and keeps the original download available for documents it cannot display.

| Check | Result |
| --- | --- |
| TypeScript, ESLint, production build | Passed. |
| Domain tests | 8 passed, including both official claim formats, input validation, attachment checksum, export, and missing evidence. |
| Browser tests in Microsoft Edge | 4 passed. Submitted a manual claim with PDF, TXT, and SVG files, refreshed and reopened it from history, rendered its PDF, and exported JSON and a ZIP. Imported an official claim, recovered its draft, linked a file to an imported reference, and submitted with the estimate missing. Checked mobile intake and followed a sample citation to its source. |
| Portable package | Python’s `zipfile` and `json` opened the browser export. File sizes and SHA-256 hashes matched all three attachments. |
| Offline PostgreSQL | Passed two-user isolation, private object metadata verification, stale draft rejection, duplicate reference rejection, submission retries, missing-estimate warnings, and investigation write restrictions. |
| Responsive workspace | Inspected the desktop workspace and confirmed the same view fits a 390 px viewport in one column. |

The demo timeline is a UI simulation. The labeled organizer examples use supplied expected outcomes and sample evidence. A newly submitted claim waits for its investigation service record.
