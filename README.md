# Project Organizer

Upload an assignment PDF, and get a split you can hand to a team. Every task points
at the exact passage it came from.

The AI proposes work packages; a small local allocator decides who does what. Then you
publish a read-only link the team can actually use.

## What works

- Upload a PDF (up to 30 MB, 100 pages).
- Every line of text becomes a source passage with its own coordinates.
- Generate a plan: work packages, source-backed acceptance criteria, and five-part
  effort scores per task.
- Local validation before you see it: full source coverage, resolved references,
  no dependency cycles, effort totals that add up.
- Assign by fixed scores, minimising handoffs and staying inside a 5-point tolerance.
- Review the split on a board, move tasks between members, approve.
- Publish a snapshot: a read-only link, one brief per member, and a highlighted PDF.

## The bit I actually care about

The model is not allowed to decide who does what. It scores the work before it knows
the team, and the allocator assigns those fixed scores. That way a proposal cannot be
quietly shaped to hit a nice-looking percentage split.

Publishing is a copy, not a pointer. Editing the project afterwards cannot change what
a link someone already has shows.

## Run locally

```sh
cp .env.example .env.local   # add your API key
uv run python -m scripts.serve
```

Open http://127.0.0.1:8765.

## Notes

- A revision is immutable once saved: editing creates the next numbered revision, and
  any edit clears the approval.
- Highlighting uses the character ranges extracted from the PDF, not a text search, so
  repeated sentences still highlight in the right place.
- Local data lives in `.data/`.

## Tests

```sh
uv run pytest -q
cd frontend && npm ci && npm test
```
