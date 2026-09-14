# Project Organizer

Upload an assignment PDF, split it into tasks, and assign each task to a team member.
Every task points at the exact passage it came from.

This is the manual half of the idea: the app extracts the text and shows it, and the
organizer decides the split. Nothing is generated yet.

## What works

- Upload a PDF (up to 30 MB, 100 pages).
- Every line of text becomes a source passage with its own coordinates.
- Review the passages, split one into two at a word boundary, merge two back together.
- Set member names and target shares.
- Approve a revision.

## Run locally

```sh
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
```
