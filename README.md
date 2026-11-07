# Divide & Concur

Turn an assignment PDF or image into a balanced team split, with every task linked to the original document.

**[Try the hosted app](https://organizer.amineaitelamiri.dev)** · Free public pilot; no account required. The backend may take a moment to wake after inactivity.

Upload → name your team → review the split → approve and share. Move tasks between members by dragging them. Team members open a read-only link, select their name and see their tasks beside the highlighted original.

## Features

- Source-linked tasks in assignment order, preserving the original numbering and wording.
- Shared instructions shown first, without adding to anyone's workload.
- Equal or custom effort shares, dependencies, and an optional project deadline.
- PDF, image, OCR, table and formula support, with original-region excerpts where needed.
- Continuous PDF scrolling, accurate highlights, individual briefs and ZIP export.
- No accounts: separate private management and public read-only links.
- Revision-specific approval and immutable published snapshots.
- Projects expire after 30 days. Organizers can delete sooner or explicitly renew.

AI proposals are estimates: review the tasks against the original before publishing. Uploaded content is sent to the configured AI provider during generation. Do not upload documents you are not permitted to share with that service.

## Run locally

Requires Python 3.12, uv, Node.js 22+, and Tesseract for scanned documents.

```sh
cp .env.example .env.local
# Add a backend API key to .env.local.
./launch.sh
```

Open http://127.0.0.1:8765. Local projects stay in `.data/`, which is excluded from Git. The launch command builds the React frontend and runs one loopback server. A project management link grants edit/delete access; keep it private.

## Stack

React/TypeScript/Vite, FastAPI/Pydantic, PyMuPDF, OpenAI Responses API or Gemini. Local storage uses SQLite and files. Hosted mode uses a private PostgreSQL schema and private Supabase Storage, with the backend enforcing capability access.

See [DEPLOYMENT.md](DEPLOYMENT.md) for the Vercel + Render + Supabase + Cloudflare setup and its free-tier limitations.

## Tests

```sh
uv run pytest -q
cd frontend
npm ci
npm test
npm run build
npm run test:e2e
```

Browser tests inject a fixture provider and use synthetic documents. They do not make paid API calls. The opt-in cloud integration test requires a separate configured cloud project and `ORGANIZER_CLOUD_TEST=1`; it checks cloud persistence, publication, restart recovery, exports, concurrency and expiry. Live AI quality must be assessed separately.

## Privacy and retention

Only the backend receives provider and storage secrets. Public links expose the approved assignment and member split to anyone who has the link; they are not indexed by a project directory. Private links are bearer credentials, not account authentication.

Expired links stop working immediately. Hosted cleanup runs hourly as well as on access/startup; physical deletion can be delayed by service outages. Downloaded copies, provider retention and infrastructure backups are outside the app's deletion scope.

## License

AGPL-3.0-only. See [LICENSE](LICENSE). This project uses PyMuPDF, which is available under the AGPL or a separate commercial license. Font licenses are included with the font assets.
