# Divide & Concur

Turn an assignment PDF into a team split where every task points at the exact
sentence it came from.

**[Try it](https://organizer.amineaitelamiri.dev)** — free pilot, no account. The
backend sleeps when idle, so the first load can take a few seconds.

## Demo

[![Watch the Divide & Concur demo](docs/demo/preview.gif)](https://amineaitelamiri.dev/projects/divide-and-concur/#project-film)

[Watch the 38-second walkthrough](https://amineaitelamiri.dev/projects/divide-and-concur/#project-film) · [Download the MP4](docs/demo/divide-and-concur.mp4) · [Sample assignment](docs/demo/statistics-lab.pdf)

Drop in a PDF, set up the team, and move a task between teammates. Preview a member's read-only brief beside the full highlighted assignment, then copy the team link. The walkthrough uses a synthetic assignment and fictional names. It shortens processing and waiting time. Effort percentages are estimates.

The [editable video source and credits](docs/demo/README.md) are included.

## Why I built it

Group projects always start the same way: someone reads the PDF out loud, everyone
guesses how much work each part is, and whoever is quietest ends up with the hardest
section.

I wanted something that keeps the original document in front of everyone while the
work gets divided, so "I didn't know I had to do that" stops being a valid excuse.

## How it works

1. Upload a PDF or a photo of the assignment. Text, positions and images are
   extracted, with OCR for scans.
2. Set the team and the effort shares.
3. The model reads the source and proposes work packages, each with source-backed
   acceptance criteria and a score. It never assigns people.
4. Code validates the proposal before you see it: every character of the source
   classified once, every reference resolved, no dependency cycles, effort totals
   consistent.
5. A small local allocator assigns the fixed scores to members, minimising handoffs
   and staying inside a 5-point tolerance where it can.
6. Review, drag things around, approve, publish. The published snapshot is a copy,
   so editing later never changes a link someone already has.

The one rule I kept coming back to: the model is not allowed to decide who does
what. It scores the work before it knows the team, and the allocator assigns those
fixed scores afterwards. Otherwise a proposal quietly bends itself to hit a
nice-looking split.

## Features

- Source-linked tasks in assignment order, keeping the original numbering and wording.
- Shared instructions shown first, with no workload attached.
- Equal or custom effort shares, dependencies, and an optional project deadline.
- PDF, image, OCR, table and formula support, with region excerpts where text alone
  would be misleading.
- Highlighted PDF, one brief per member, and a ZIP with an audit manifest.
- No accounts: a private management link for editing, a public link for viewing.
- Approval is per revision, and publishing copies that revision.
- Projects expire after 30 days. Organizers can delete sooner or renew.

AI proposals are estimates, so read them against the original before publishing. The
uploaded document is sent to the configured provider during generation, so don't
upload anything you can't share with that service.

## Run it locally

Needs Python 3.12, [uv](https://docs.astral.sh/uv/), Node 22+, and Tesseract (only
for scanned PDFs).

```sh
cp .env.example .env.local     # then put your API key in it
./launch.sh
```

Open http://127.0.0.1:8765. Projects live in `.data/`, which is git-ignored. The
launch script builds the frontend and runs one loopback server. The management link
grants edit and delete access, so keep it private.

## Stack

React + TypeScript + Vite on the front, FastAPI + Pydantic on the back, PyMuPDF for
the PDF work, OpenAI or Gemini for the planning pass. SQLite and plain files
locally; PostgreSQL and private object storage when hosted.

See [DEPLOYMENT.md](DEPLOYMENT.md) for the Vercel + Render + Supabase + Cloudflare
setup and its free-tier limitations.

## Tests

```sh
uv run pytest -q

cd frontend
npm ci
npm test
npm run build
npm run test:e2e
```

The browser tests inject a fake provider and use synthetic PDFs, so they never make
a paid API call. The cloud integration test is opt-in (`ORGANIZER_CLOUD_TEST=1`)
and needs a real configured project. Everything else runs offline.

## Privacy

Only the backend holds provider and storage secrets. A public link shows the
approved split to anyone who has it, but there is no directory to browse. Private
links are bearer tokens, not accounts.

Expired links stop working immediately. Cleanup runs hourly when hosted, but deleting
a project does not reach copies you already downloaded, or whatever the provider
keeps on its side.

## License

AGPL-3.0-only. See [LICENSE](LICENSE). PyMuPDF is AGPL or commercial; the bundled
fonts ship with their own license file.
