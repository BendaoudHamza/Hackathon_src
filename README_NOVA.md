# VeriClaim — Team NOVA

AXA HackShield Graduate Hackathon 2026

## Overview

VeriClaim is a multimodal insurance claim investigation
prototype combining document intelligence, computer vision,
image authenticity analysis and explainable decision rules.

The system assists insurance investigators rather than
replacing their final judgment.

## Architecture

Claim form + documents + vehicle photographs
                    |
          Evidence verification
                    |
      OCR / YOLO / Authenticity analysis
                    |
              EvidenceStore
                    |
       Consistency and fraud assessment
                    |
       Explainable coverage recommendation
                    |
          Investigator workspace

## Technologies

- React, TypeScript, Vite and Tailwind CSS
- Python 3.12
- PaddleOCR and PaddlePaddle
- PyTorch and Ultralytics YOLO
- Hugging Face Transformers
- JSON Schema validation
- Deterministic fraud and coverage rules

## Installation

Install GNU Make, Python 3.12, and Node.js 22.12 or newer. From the repository root on Windows, macOS, or Linux:

```sh
make build
make dev
```

`make build` installs the locked npm dependencies, creates the Python environment, installs the document and OCR dependencies, and writes the frontend build to `frontend/dist`. Use `make setup` to install dependencies without building. Use `make test` to run the Python and TypeScript tests.

### Shared Supabase workspace

`make dev` uses the shared Supabase URL and publishable key in `frontend/.env`. Sign in with an investigator account to access that account's claims and saved evidence. Set the two Vite variables in `frontend/.env.local` to use a different project.

To process new documents locally, set `SUPABASE_URL` and `SUPABASE_SECRET_KEY` in the ignored root `.env`. Vite starts the evidence worker when its key is configured. On a remote deployment, serve `frontend/dist` as the frontend and run `make worker` on the backend with those variables set in its environment.

### Optional vehicle analysis

Run `make setup-vision` to install the YOLO and image-authenticity packages before preparing the checkpoints below.

### Pretrained model preparation

Review the upstream model licenses and usage restrictions
before downloading or using their weights.

The vehicle analyzer expects both checkpoints in the local
Hugging Face cache.

```bash
.venv/bin/python - <<'PY'
from huggingface_hub import hf_hub_download

for repo, filename in [
    ("shanexf/car-damage-yolo11m-ft", "damage_best.pt"),
    ("shanexf/car-panel-yolo11s-seg-scratch", "panel_best.pt"),
]:
    print(hf_hub_download(repo_id=repo, filename=filename))
PY
```

PaddleOCR and the authenticity classifier may download
additional pretrained models on their first execution.

## Run the local demonstration

No Supabase credentials or authentication are required
in local demo mode.

```sh
make demo
```

Open http://127.0.0.1:5175 in your browser.

Keep the terminal running while processing claims.

## AI components

### Document intelligence

PaddleOCR extracts accident declarations and scanned repair
estimates. Searchable PDFs, TXT and structured JSON documents
can be processed directly.

### Computer vision

Two pretrained YOLO models are combined:

- Damage detection
- Vehicle component segmentation
- Spatial association between damage boxes and panel masks
- Semantic compatibility checks
- Explicit uncertainty and human-review flags

Models:

- shanexf/car-damage-yolo11m-ft
- shanexf/car-panel-yolo11s-seg-scratch

### Image authenticity

Model: Tamarillo/ai-image-forensics-guard-tiny

The classifier provides experimental AI-generation signals.
File checksums and image metadata provide supplementary
integrity information.

These signals do not establish photograph authenticity
or prove fraud.

### Fraud assessment

NOVA Risk V2 aggregates distinct evidence contradictions:

| Indicator | Weight |
|---|---:|
| Temporal contradictions | 0.50 |
| Significant financial contradiction | 0.50 |
| Smaller financial contradiction | 0.20 |
| Policy identifier contradiction | 0.50 |
| Possible AI-generated photograph | 0.20 |
| Exact duplicate photograph | 0.10 |

Correlated indicators within each category are not
double-counted. The total is capped at 1.00.

A score of at least 0.50 represents high review priority.
Incomplete assessments can return unknown risk.

These weights are experimental heuristics, not calibrated
probabilities of fraud.

### Decision engine

The engine compares structured evidence against policy
conditions, retrieves contract clauses and generates:

- Coverage recommendation
- Fraud or human-review routing
- Evidence citations
- Consistency findings
- Preliminary deductible-adjusted eligible amount
- Investigation report and decision letter

All final claim decisions require investigator validation.

## Evaluation

Run backend tests:

```bash
.venv/bin/python -m unittest discover -s backend/tests -v
```

Run the official synthetic benchmark:

```bash
.venv/bin/python -m evaluation.run_official_cases
```

### Measured results

| Metric | Result |
|---|---:|
| Backend unit tests | 30/30 |
| Official cases executed | 4/4 |
| Coverage decision agreement | 50% |
| Routing agreement | 50% |
| Fraud-risk agreement | 50% |
| Citation reference validity | 50/50 |
| Mean synthetic benchmark latency | 0.212 s |

The latency measurement does not represent full photographic
inference or OCR performance.

### Official scenarios

| Case | Coverage recommendation | Routing | Risk |
|---|---|---|---|
| SYN-001 | Undetermined | Human review | Unknown |
| SYN-002 | Undetermined | Human review | Unknown |
| SYN-003 | Undetermined | Fraud review | High |
| SYN-004 | Undetermined | Fraud review | High |

SYN-001 uses an unsupported synthetic SVG vehicle image.

SYN-004 reuses a repair estimate of EUR 1850 dated
18 November 2026, whereas the claim declares EUR 3100
and an incident on 28 November 2026.

The engine flags these contradictions instead of overriding
its evidence checks to match the expected answer.

An additional mechanical-failure control with consistent
documents produced the correct not-covered recommendation,
with conservative human-review routing and unknown risk.

The original benchmark was preserved unchanged.

Results:
- results/official_evaluation.json
- results/mechanical_control.json

### Live demonstration

A consistent photographic claim produced:

- Covered recommendation
- Low fraud risk, index 0.00
- EUR 1850 estimate
- EUR 300 deductible
- EUR 1550 preliminary eligible amount
- Human review

A contradictory photographic claim produced:

- Undetermined coverage
- High fraud risk, index 1.00
- Fraud review
- Traceable financial, temporal and policy contradictions

## Limitations

- The official benchmark contains only four synthetic cases.
- No independent real-world fraud calibration is available.
- Vehicle detection and component association can be incorrect.
- Damage-to-repair-cost correspondence remains incomplete.
- SVG illustrations are not supported by photographic models.
- Citation existence does not establish semantic correctness.
- Model licensing and redistribution permissions require review.
- Local demo results are stored in the browser.
- The local development API is not intended for public deployment.
- No production insurance decision should rely solely on this prototype.

## Cost

Inference runs locally without paid inference API calls.
Hardware, electricity and initial model downloads are excluded.

## Team

NOVA — Mohammed VI Polytechnic University

VeriClaim is an experimental hackathon prototype.
