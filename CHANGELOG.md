# Changelog

All notable changes to Prompt Library will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.2.0] - 2026-12-29

### Added

- **List, Grid, and Tile view modes** with a compact view switcher persisted in `localStorage` and panel snapshots; expanded cards span full width in Grid and Tile views.
- **Duplicate detection and cleanup (`insights.py`)** with an exact normalized-text pass before bounded token-Jaccard similarity, shared-seed grouping, threshold selector (`60%` / `75%` / `90%` / `Exact`), symmetrical **Merge → left / Merge → right** (relinking `files`, `generations`, and `prompt_workflows`, merging tags/notes/title/favorite/collections, and snapshotting `keep_id` for undo), and **Hide right**.
- **Side-by-side generation comparison** (`/prompt_library/compare`) with unified prompt diffs, truncation protection (`MAX_DIFF_CHARS = 32768`), similarity scores, and metadata diff table.
- **Prompt version history** (`prompt_versions` table, keeping `PRAGMA user_version=3` for v1.1 backup compatibility) capped at 50 versions per prompt, with view and restore endpoints and UI.
- **Advanced metadata search** (`model`, `lora`, `sampler`, `scheduler`, `seed`, `resolution`, `date_from`, `date_to`) using key-aware `json_extract` filtering, collapsible **Filters (N)** bar with date inputs and **Clear filters**, and full support in **Select all matching** and **Export matching**.
- **Library health & WAL diagnostics** (`db.health()`, `db.lock_stats()`, `db.checkpoint_wal()`, `db.reclaim_space()`) surfaced inside **Settings and backups** with **Check integrity**, **Checkpoint WAL**, and **Reclaim space** (`VACUUM` + orphan preview pruning coordinated via `service.maintenance`).
- **Keyboard shortcuts**: `/` (focus search), `ArrowDown`/`j` and `ArrowUp`/`k` (navigate cards), `Enter` (expand/collapse), `c` (copy focused prompt), and `?` (shortcut legend toast).
- **Architecture documentation (`ARCHITECTURE.md`)**, standalone search benchmark (`tools/bench_search.py`), and cross-platform CI matrix (`.github/workflows/ci.yml`, Python 3.10–3.13 × Linux/Windows/macOS + Node frontend checks).

### Security

- Enforce a 16 MiB limit on JSON request bodies (`routes._body()`), returning HTTP 413 for oversized payloads and HTTP 400 for negative `Content-Length` headers.
- Scrub internal filesystem paths from client-facing HTTP error strings and reject non-finite (`NaN`/`inf`) date filter values.
- Document the trusted ComfyUI server assumption for destructive HTTP endpoints.

### Fixed

- Share scan polling across active panels, release hidden sidebar resources, and close dialogs whose target node or graph is no longer active.
- Make sidebar, legacy-button, and node-widget registration idempotent; separate job dialogs and styles into frontend modules.
- Isolate production archive jobs in killable processes and share a ten-second deadline across extension shutdown waits. Persist restore recovery before changing the live library.
- Move scan snapshots, pending work, and observed paths into temporary SQLite storage to bound Python record retention, and track `(st_dev, st_ino, st_mtime_ns, st_size)` to detect mid-scan replacements with identical mtime and size.
- Reopen import previews from Recent jobs with the same review UI as a new upload; add previous-page controls to bounded lists.
- Isolate image metadata, thumbnail decoding, and PyAV operations in child processes and track FFmpeg/ffprobe processes with deadlines, output limits, and shutdown cancellation.
- Reuse a single decoded image for new prompt and generation previews without overwriting valid previews.
- Mark and lock archive staging directories so startup can safely reclaim abandoned staging files.
- Refresh expanded generation galleries and workflow lists when library data reloads, while preserving loaded gallery pages during selection-only rerenders.
- Continue scanning remaining files when a source disappears or becomes inaccessible during thumbnail processing, recording a per-file diagnostic.
- Apply the hidden capture setting to hidden filenames as well as hidden directories. Previously indexed records remain saved.
- Stop browser job polling when progress dialogs close without cancelling server jobs or reopening completion dialogs afterward.
- Validate explicit selections on the selection endpoint and return HTTP 400 for missing, malformed, or ambiguous selections. Preserve existing export defaults.
- Move `thumbs/` and `previews/` directory walking outside `db._lock` in `db.health()` and add composite SQLite indexes (`idx_generations_prompt_mtime`, `idx_prompts_last_seen`) for faster lookups.
- Fix shared debounce timer dropping rapid edits across search and advanced filter inputs, preserve `adv` filter values in `panel.snapshot()`, reset `activeIndex` on filter/page changes, and guard overlay handlers with user-facing error toasts.

### Documentation

- Document repository-only updates: the Releases page and release ZIPs will no longer receive updates.
- Add Git update instructions and a one-time migration from release ZIP installations to a Git checkout.
- Explain gallery refresh behavior, hidden-file capture, and how to check jobs after closing progress dialogs.

### Tests

- Add production worker round-trip, forced worker termination, restore-crash recovery, incremental JSON compatibility, and archive memory-bound regressions.
- Run the real aiohttp integration tests, including malformed JSON, oversized JSON (HTTP 413), and paginated report checks, using temporary test dependencies.
- Exercise the real frontend/backend in a disposable browser harness for sidebar cleanup, legacy dialogs, repeated closure, and keyboard focus.
- Add regressions for gallery invalidation, job observation cancellation, disappearing preview sources, hidden filenames, selection endpoint validation, executor failure recovery, inode swaps, restore fault injection before `finish()`, version capping, duplicate detection/merging with provenance relinking, comparison diff truncation, and route security helpers.
- Current local regression run: 134 Python tests ran (131 passed, 3 skipped without `aiohttp` installed); 14 frontend tests, Python compile checks, and JS syntax checks passed. Full ComfyUI integration remains a separate maintainer check.

## [1.1.0] - 2026-11-03

### Security

- Validate portable prompt details, stages, metadata, and generation records before importing. Reserved fields such as record IDs cannot be overridden through imported details; existing stored details are also read through a whitelist.
- Reject oversized archive previews before decompression and enforce bounded reads, checksums, ownership checks, and image validation.
- Apply symlink policy to files as well as folders. External targets require both enabled traversal and an explicitly allowed directory. Recheck permissions when serving originals; revoking access preserves saved prompts and previews.
- Require explicit, validated selections for bulk operations. Missing selections no longer affect the entire library.

### Recovery and compatibility

- Write new local backups in recovery format v2 using a SQLite snapshot, compact manifest, and checksummed previews. Validate staged backups before publication.
- Restore local recovery backups independently of portable upload limits, including legacy v1 local backups. Preserve safety backups, the local backup catalogue, and rollback of database and previews after restore failures.
- Keep portable ZIP export/import for sharing. Recovery-v2 archives are restored through the backup catalogue, not portable import.
- Reject oversized portable exports without publishing partial files. Retain the 64 MiB portable manifest limit and 2 MiB preview limit.

### Correctness

- Respect saved capture and traversal settings from startup; disabling capture prevents the initial automatic scan.
- Make a personal copy when editing text associated with a saved workflow, keeping the original workflow and generation provenance intact.
- Display metadata and stage details from the same newest generation, using source time and generation ID as the ordering criteria.
- Share workflow discovery between prompt extraction and workflow storage, including case-insensitive metadata and direct API graphs in comments. Bump the extractor version to backfill existing files.
- Try ffprobe when an installed PyAV reader fails, retaining both diagnostics if neither reader succeeds.
- Keep import report publication inside the import transaction so report failures roll back changes.

### Resource handling and performance

- Persist background job metadata, fail interrupted jobs on restart without replaying them, and reconcile orphaned artifacts.
- Limit active/queued/uploading jobs to 32, retained terminal records to 1,000, retention to 24 hours, and temporary job artifacts/reservations to 8 GiB. Protect active inputs from eviction and return HTTP 429 with retry guidance when admission fails.
- Store full import conflict reports on disk, with a 256 MiB limit. Return at most 100 conflicts with shortened long fields in job responses and provide full report downloads.
- Export from consistent database snapshots, select relevant rows in SQL, and stream preview copying and database hashing. Release the live database lock before backup compression and hashing.
- Cache thumbnail validation in a bounded 4,096-entry cache, batch scanner asset lookups, and back off failed thumbnail generation up to one hour. Forced scans bypass retry backoff.
- Move preview fallback database work off the HTTP event loop.
- Preserve loaded gallery pages during unrelated panel rerenders, cancel obsolete requests, and dispose panel/gallery resources while retaining media playback cleanup.

### Tests and packaging

- Add archive, recovery, media permission, job lifecycle, scanner, provenance, and interruption regressions, plus real aiohttp concurrency tests.
- Add frontend lifecycle tests for gallery retention, stale responses, request cancellation, disposal, and media cleanup.
- Include the validation module, frontend lifecycle module, and this changelog in release packaging; run HTTP and frontend tests in the release workflow.

## [1.0.0] - 2026-11-02

### Added

- Initial release of Prompt Library for ComfyUI.
- Automatic background output directory scanning and metadata extraction for images, videos, and audio.
- Canvas workflow snapshot preservation and isolated tab restoration.
- SQLite-backed local library under `user/prompt_library/`.
- Media gallery with thumbnail previews and HTML5 video/audio playback.
- Custom collections, tags, favorites, and multi-page bulk actions.
- Portable archive exports and imports with deduplication.
- Scheduled and manual backup and restore support.

