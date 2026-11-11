# Divide & Concur

Turn a shared brief into a balanced team split, with tasks linked to the original document.

[Try the live app](https://divide-concur.amineaitelamiri.dev) ·
[Watch the demo](https://amineaitelamiri.dev/projects/divide-and-concur/#project-film)

Upload a PDF or image, choose the project type, and enter your teammates and target
workload shares. Review the proposed split, drag tasks between members, then share
a read-only link. Everyone can view their tasks beside the highlighted original.

- Academic assignments, research and analysis, or other shared projects.
- Original numbering and source passages, with shared instructions shown first.
- Equal or custom effort shares and an optional project deadline.
- Highlighted PDFs and downloadable member briefs.
- No accounts: private management links, public team links, and 30-day expiration.

The AI identifies and scores work; code validates references and assigns tasks to
members. Effort estimates can be imperfect, so review the split before sharing.
Generation sends document text and relevant images to the configured AI provider.

## Demo

[![Watch Divide & Concur](assets/demo.gif)](https://amineaitelamiri.dev/projects/divide-and-concur/#project-film)

The 46-second walkthrough uses a [sample brief](assets/sample-brief.pdf) and fictional
teammates. Processing time is shortened and the initial equal split is staged.

## Run locally

Install Python 3.12, [uv](https://docs.astral.sh/uv/), and Node.js 22+.
Scanned documents also need Tesseract with English language data.

```sh
git clone https://github.com/Amine-AITELAMIRI/divide-and-concur.git
cd divide-and-concur
cp .env.example .env.local
# Add your provider API key to .env.local.
./launch.sh
```

Open http://127.0.0.1:8765. The launcher installs dependencies, builds the frontend,
and starts the local server. Projects are saved in the ignored `.data/` directory.
AI requests use your API key and may incur provider charges. Keep private management
links to reopen, edit, or delete projects.

## Start with these files

React, TypeScript and Vite power the interface; FastAPI, Pydantic and PyMuPDF handle
planning, validation and PDF processing. Local storage uses SQLite and files.

- [Task allocation](backend/allocation.py): assigns work using fixed effort scores,
  workload targets and dependencies.
- [Plan validation](backend/planning_validation.py): checks source references,
  scoring consistency and dependency structure.
- [PDF processing](backend/pdf.py): extracts source positions and exports highlighted
  assignments and member briefs.
- [Team board](frontend/src/TeamBoard.tsx): reviews and reassigns tasks.
- [Sharing](backend/sharing.py): publishes read-only snapshots of approved revisions.

## Tests

```sh
uv run pytest -q
cd frontend
npm ci
npm test
npm run build
npm run test:e2e
```

The regular tests use synthetic documents and fake providers, with no paid API calls.
[Planning tests](tests/test_planning.py) cover allocation and dependencies;
[sharing tests](tests/test_sharing.py) check publication isolation and access control.
Cloud integration tests require explicit opt-in and a configured test environment.

## License

[AGPL-3.0-only](LICENSE). Bundled fonts retain their license notices. PyMuPDF is
available under AGPL or a commercial license.

The linked demo uses “Happy Beats / Business Moves Vol. 11” by
[Sascha Ende](https://ende.app/en), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/),
trimmed, mixed and faded. Its music is licensed separately from the application code.
