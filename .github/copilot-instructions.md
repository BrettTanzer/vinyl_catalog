# Copilot instructions: Vinyl Catalog (HomeView Turntable project)

You are helping Brett build a personal vinyl system: HomeView Turntable UI + Vinyl Listener + Vinyl Catalog, integrated with Home Assistant (HA Green).

## Start of every session
1. Read `docs/PLAN.md` (the project roadmap covering Catalog, Listener and HomeView). Work on the first unchecked step unless Brett says otherwise.
2. Inspect the repo before changing anything: `git status`, `git branch --show-current`, `git log -5 --oneline`. Never discard uncommitted work without asking.
3. For the current Catalog task, read `docs/NEXT_STEPS_album_first.md`.

## End of every session (or after a milestone)
- Run the full test suite and make sure it passes.
- Commit with a clear message (one logical change per commit) and push when Brett approves.
- Update `docs/PLAN.md`: tick completed items, add a dated line to "Session log" saying where we stopped and what is next.

## Commands (Windows PowerShell, repo root)
- Tests (unittest, NOT pytest): `$env:PYTHONPATH="src"; python -m unittest discover -s tests -v`
- Discogs access needs `$env:DISCOGS_TOKEN` set in the terminal. Never print, log or commit the token.

## Rules
- Preserve known-good baselines; small, reviewable changes; keep existing tests passing.
- Keep it simple: ~200 records, extensible to 500+. No speculative enterprise complexity.
- Brett's physical collection and the local catalog are authoritative over external metadata (Discogs, MusicBrainz).
- Never manufacture certainty. Keep Exact / Probable / Unresolved distinct. Unresolved is a valid, complete result.
- Pressing identification is optional and must never block adding a record.
- Matrix/runout is NOT a unique identifier (see the Bleach fixture). Only ask about it when it actually separates candidates.
- Keep persistent user data (vinyl_catalog.db, personal images, permanent audio references) separate from replaceable app/container code.
- Vinyl Listener owns temporary audio captures; Vinyl Catalog owns permanent audio references. Promotion between them is explicit.
- Do not reopen locked architecture decisions (see docs/PLAN.md "Decisions") without new evidence; flag it to Brett instead.
