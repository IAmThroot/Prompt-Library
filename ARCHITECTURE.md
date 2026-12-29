# Architecture and Module Ownership

Prompt Library uses a modular architecture with a single owner for each resource and lifecycle boundary.

| Module | Single Responsibility | Notes |
| --- | --- | --- |
| `db.py` | SQLite connections, transactions, schema, lock instrumentation, health/WAL checks, prompt CRUD, version history | All writes serialize through `db._lock`; `db.lock_stats()` tracks wait/hold times and slow queries. |
| `scanner.py` | Filesystem traversal, change detection, retry scheduling, thumbnail trigger | Tracks `(st_dev, st_ino, st_mtime_ns, st_size)` to detect mid-read replacements. |
| `scan_index.py` | Disk-backed temporary SQLite snapshot and scan work queue | Bounds Python memory during large directory scans; stores inode/mtime_ns as `TEXT`. |
| `extract.py` | Metadata parsing and prompt/conditioning graph extraction | Shared workflow discovery across prompt extraction and workflow storage. |
| `library.py` | Workflows, collections, settings, symlink policy, bulk operations | Enforces `permitted_path()` and explicit bulk selection validation. |
| `insights.py` | Read-only duplicate detection and side-by-side entry comparison | Bounded candidate scan using token Jaccard similarity and shared-seed grouping. |
| `archives.py` | Portable ZIP export/import and recovery-v2 backup/restore | Separate limits for portable sharing vs. local recovery backups. |
| `archive_records.py` | Streaming archive record serialization and validation | Keeps archive handling disk-backed and bounded. |
| `restore_recovery.py` | Persistent restore journal and crash recovery | Blocks library access if interrupted restore recovery fails. |
| `service.py` | Background job persistence, capacity limits, shutdown coordination | Enforces active job count, retention, and temporary artifact budgets. |
| `job_executor.py` | Single daemon supervisor thread for background jobs | Clears callable/result references immediately after completion. |
| `job_process.py` | Killable worker subprocesses for archive operations | Bounded shutdown deadline reaps stalled child processes. |
| `media_process.py` | Isolated media/image decoding and FFmpeg/ffprobe tracking | Enforces timeouts, output limits, and shutdown cancellation. |
| `cancellation.py` | Cooperative cancellation checkpoints and SQLite progress hook | Propagates cancellation cleanly across queries and workers. |
| `staging.py` | Locked temporary staging directories | Startup reclaims only abandoned directories holding a stale lock marker. |
| `validation.py` | Strict input/record schemas and detail whitelisting | Prevents reserved field overrides during import and legacy reads. |
| `routes.py` | HTTP routing, JSON payload limits (16 MiB), error mapping | Assumes a trusted ComfyUI server environment. |
| `web/lifecycle.js` | Frontend request abortion, retained resources, polling, surface registry | Zero ComfyUI/DOM dependencies; tested directly in Node. |
| `web/jobs.js` | Frontend job progress dialog and observation lifecycle | Aborts polling when dialogs close without cancelling server jobs. |
| `web/styles.js` | Stylesheet constants | Kept separate from runtime logic. |
| `web/prompt_library.js` | ComfyUI extension registration, panels, modals, health/compare/duplicates/history UI | Uses `lifecycle.js` primitives as the single owner for panel/media disposal. |

## Maintenance Guidelines

- **Database locking**: Do not remove `db._lock` without measuring `db.lock_stats()` under real contention and preserving exclusive coordination for restore operations.
- **Recovery compatibility**: Keep `PRAGMA user_version=3` when adding optional tables with `CREATE TABLE IF NOT EXISTS` so existing v1.1 recovery backups remain restorable.
- **Trusted host boundary**: Destructive HTTP endpoints rely on ComfyUI's network binding, authentication, and origin protections.
