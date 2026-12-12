# VeriClaim frontend

From the repository root, run these commands with Node.js 22.12 or later.

```powershell
cd frontend
npm.cmd ci
npm.cmd run dev
```

Open [the local app](http://127.0.0.1:5173). With both Supabase values blank, demo claims and files are stored in this browser. For Supabase, copy [.env.example](.env.example) to `.env.local` with the project URL and publishable key, then sign in with your investigator account. The app shows the claims and saved evidence available to that account.

`npm.cmd run dev` also starts the Python OCR worker when live Supabase and the local worker environment are configured. See [the one-time OCR setup](docs/local-evidence.md) for the Python dependencies, backend settings, and synthetic test files.

See [architecture and verification](docs/frontend-architecture.md) and [the Supabase and Python handoff](docs/integration-contracts.md).
