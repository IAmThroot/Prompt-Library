"""SQLite storage. Prompts live here independently of the files they came from,
so deleting or moving an image/audio/video never removes its prompt."""
import io
import json
import os
import sqlite3
import shutil
import tempfile
import threading
import time
from contextlib import contextmanager, closing
from collections import OrderedDict
from . import validation, media_process, cancellation

import folder_paths

from .extract import norm, prompt_hash, EXTRACTOR_VERSION

SCHEMA = """
CREATE TABLE IF NOT EXISTS prompts (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    hash       TEXT UNIQUE NOT NULL,
    title      TEXT NOT NULL DEFAULT '',
    positive   TEXT NOT NULL DEFAULT '',
    negative   TEXT NOT NULL DEFAULT '',
    extra      TEXT NOT NULL DEFAULT '[]',
    meta       TEXT NOT NULL DEFAULT '{}',
    tags       TEXT NOT NULL DEFAULT '',
    notes      TEXT NOT NULL DEFAULT '',
    favorite   INTEGER NOT NULL DEFAULT 0,
    deleted    INTEGER NOT NULL DEFAULT 0,
    origin     TEXT NOT NULL DEFAULT 'scan',      -- 'scan' (found in outputs) or 'saved' (saved by hand)
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    last_seen  REAL NOT NULL                      -- newest file time, or save time
);
CREATE TABLE IF NOT EXISTS files (
    path       TEXT PRIMARY KEY,                  -- relative to the outputs folder
    prompt_id  INTEGER,
    media_type TEXT NOT NULL,
    mtime      REAL NOT NULL,
    size       INTEGER NOT NULL,
    missing    INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_files_prompt ON files(prompt_id);
"""

_lock = threading.RLock()
_lock_stats_guard = threading.Lock()
_lock_stats = {"acquisitions": 0, "total_wait_ms": 0.0, "max_wait_ms": 0.0,
               "total_hold_ms": 0.0, "max_hold_ms": 0.0, "slow_queries": 0}
_db_path = None
_blocked_for_recovery = False


def lock_stats():
    with _lock_stats_guard:
        return dict(_lock_stats)


class RecoveryRequired(RuntimeError):
    """Library access is gated until an interrupted restore has recovered."""



def data_dir():
    try:
        base = folder_paths.get_user_directory()
    except AttributeError:  # older ComfyUI
        base = os.path.join(folder_paths.base_path, "user")
    path = os.path.join(base, "prompt_library")
    os.makedirs(os.path.join(path, "thumbs"), exist_ok=True)
    return path


def output_root():
    return os.path.realpath(folder_paths.get_output_directory())


def init():
    global _db_path
    _db_path = os.path.join(data_dir(), "library.db")
    from . import restore_recovery
    restore_recovery.recover()
    # SQLite's backup API includes committed WAL data. Back up before schema changes.
    with _lock:
        conn = sqlite3.connect(_db_path)
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        exists = conn.execute("SELECT 1 FROM sqlite_master WHERE name='prompts'").fetchone()
        if exists and version < 3:
            backup = _db_path + (".before-v2.bak" if version < 2 else ".before-v3.bak")
            if not os.path.exists(backup):
                with closing(sqlite3.connect(backup + ".tmp")) as destination:
                    conn.backup(destination)
                os.replace(backup + ".tmp", backup)
        conn.close()
    with db() as conn:
        conn.executescript(SCHEMA)
        conn.execute("BEGIN IMMEDIATE")
        columns = {r["name"] for r in conn.execute("PRAGMA table_info(files)")}
        if "root" not in columns:
            conn.execute("ALTER TABLE files RENAME TO legacy_files")
            conn.execute("DROP INDEX IF EXISTS idx_files_prompt")
            conn.execute("""CREATE TABLE files (
                root TEXT NOT NULL, path TEXT NOT NULL, prompt_id INTEGER,
                media_type TEXT NOT NULL, mtime REAL NOT NULL, size INTEGER NOT NULL,
                missing INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'pending',
                error TEXT, extractor INTEGER NOT NULL DEFAULT 0, attempts INTEGER NOT NULL DEFAULT 0,
                retry_at REAL NOT NULL DEFAULT 0, PRIMARY KEY(root,path))""")
            conn.execute("""INSERT INTO files(root,path,prompt_id,media_type,mtime,size,missing)
                SELECT ?,path,prompt_id,media_type,mtime,size,missing FROM legacy_files""", (output_root(),))
            conn.execute("DROP TABLE legacy_files")
            conn.execute("CREATE INDEX idx_files_prompt ON files(prompt_id)")
        conn.execute("""CREATE TABLE IF NOT EXISTS generations (
            id INTEGER PRIMARY KEY, prompt_id INTEGER NOT NULL, root TEXT NOT NULL,
            path TEXT NOT NULL, mtime REAL NOT NULL, size INTEGER NOT NULL,
            extractor INTEGER NOT NULL, snapshot TEXT NOT NULL, created_at REAL NOT NULL,
            UNIQUE(root,path,mtime,size,extractor))""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_generations_prompt ON generations(prompt_id)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_generations_prompt_mtime ON generations(prompt_id, mtime DESC, id DESC)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_prompts_last_seen ON prompts(deleted, last_seen DESC, id DESC)")
        conn.execute("""CREATE TABLE IF NOT EXISTS prompt_details (
            prompt_id INTEGER PRIMARY KEY, details TEXT NOT NULL)""")
        conn.execute("""CREATE TABLE IF NOT EXISTS prompt_versions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            prompt_id INTEGER NOT NULL,
            title TEXT NOT NULL DEFAULT '',
            positive TEXT NOT NULL DEFAULT '',
            negative TEXT NOT NULL DEFAULT '',
            tags TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            created_at REAL NOT NULL)""")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_prompt_versions_prompt ON prompt_versions(prompt_id, id DESC)")
        from . import library
        library.migrate(conn)


def _cancel_query():
    try:
        cancellation.checkpoint()
        return 0
    except cancellation.Cancelled:
        return 1


@contextmanager
def db():
    cancellation.checkpoint()
    wait_start = time.perf_counter()
    with _lock:
        acquired = time.perf_counter()
        wait_ms = (acquired - wait_start) * 1000.0
        try:
            cancellation.checkpoint()
            if _blocked_for_recovery:
                raise RecoveryRequired('Interrupted restore requires recovery before library access; restart ComfyUI')
            conn = sqlite3.connect(_db_path, timeout=30)
            conn.row_factory = sqlite3.Row
            conn.set_progress_handler(lambda: _cancel_query(), 10000)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            try:
                yield conn
                cancellation.checkpoint()
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()
        finally:
            hold_ms = (time.perf_counter() - acquired) * 1000.0
            with _lock_stats_guard:
                _lock_stats["acquisitions"] += 1
                _lock_stats["total_wait_ms"] += wait_ms
                if wait_ms > _lock_stats["max_wait_ms"]:
                    _lock_stats["max_wait_ms"] = wait_ms
                _lock_stats["total_hold_ms"] += hold_ms
                if hold_ms > _lock_stats["max_hold_ms"]:
                    _lock_stats["max_hold_ms"] = hold_ms
                if hold_ms >= 250.0:
                    _lock_stats["slow_queries"] += 1


# --------------------------------------------------------------------------- #
# Writing
# --------------------------------------------------------------------------- #

def upsert_prompt(conn, data, explicit, seen_ts=None, title="", tags="", notes=""):
    """Insert a prompt or find the existing one with the same text.

    explicit=True means the user saved it on purpose: it un-hides a removed prompt
    and marks it as 'saved'. Returns (id, created).
    """
    pos, neg = norm(data.get("positive")), norm(data.get("negative"))
    digest = prompt_hash(pos, neg, data.get("extra"))
    now = time.time()
    seen_ts = seen_ts or now
    row = conn.execute("SELECT * FROM prompts WHERE hash=?", (digest,)).fetchone()
    if not row and not explicit:
        # A legacy removal must remain hidden even when extraction gains stage support.
        row = conn.execute("SELECT * FROM prompts WHERE hash=? AND deleted=1",
                           (prompt_hash(pos, neg),)).fetchone()
    if row:
        sets = {"last_seen": max(row["last_seen"] or 0, seen_ts)}
        created = False
        if explicit:
            created = bool(row["deleted"])
            sets.update(deleted=0, origin="saved", updated_at=now)
            if title:
                sets["title"] = title
            if tags:
                sets["tags"] = ", ".join(dict.fromkeys(t.strip() for t in (row["tags"] + "," + tags).split(",") if t.strip()))
            if notes and notes not in row["notes"].split("\n\n"):
                sets["notes"] = "\n\n".join(x for x in (row["notes"], notes) if x)
        conn.execute(f"UPDATE prompts SET {','.join(k + '=?' for k in sets)} WHERE id=?", (*sets.values(), row["id"]))
        if any(data.get(k) for k in ("warnings", "provenance", "stages")):
            conn.execute("UPDATE prompts SET meta=? WHERE id=?", (json.dumps(data.get("meta") or {}), row["id"]))
            conn.execute("INSERT OR REPLACE INTO prompt_details VALUES (?,?)",
                         (row["id"], json.dumps({k: data.get(k) for k in ("warnings", "provenance", "stages")})))
        return row["id"], created
    cur = conn.execute(
        "INSERT INTO prompts(hash,title,positive,negative,extra,meta,tags,notes,origin,created_at,updated_at,last_seen)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        (digest, title, pos, neg, json.dumps(data.get("extra") or [], ensure_ascii=False), json.dumps(data.get("meta") or {}),
         tags, notes, "saved" if explicit else "scan", now, now, seen_ts))
    conn.execute("INSERT INTO prompt_details VALUES (?,?)",
                 (cur.lastrowid, json.dumps({k: data.get(k) for k in ("warnings", "provenance", "stages")})))
    return cur.lastrowid, True


def save_prompt(data, title="", tags="", notes=""):
    with db() as conn:
        return upsert_prompt(conn, data, explicit=True, title=title.strip(), tags=tags.strip(), notes=notes.strip())


MAX_PROMPT_VERSIONS = 50


def _record_version(conn, pid, row):
    conn.execute("""INSERT INTO prompt_versions(prompt_id,title,positive,negative,tags,notes,created_at)
        VALUES (?,?,?,?,?,?,?)""",
        (pid, row["title"], row["positive"], row["negative"], row["tags"], row["notes"], time.time()))
    conn.execute("""DELETE FROM prompt_versions WHERE prompt_id=? AND id NOT IN (
        SELECT id FROM prompt_versions WHERE prompt_id=? ORDER BY id DESC LIMIT ?)""",
        (pid, pid, MAX_PROMPT_VERSIONS))


def update_prompt(pid, fields):
    with db() as conn:
        row = conn.execute("SELECT * FROM prompts WHERE id=?", (pid,)).fetchone()
        if not row:
            raise KeyError(pid)
        vals = {}
        for key in ("title", "tags", "notes"):
            if key in fields:
                vals[key] = str(fields[key]).strip()
        if "favorite" in fields:
            vals["favorite"] = 1 if fields["favorite"] else 0
        if "positive" in fields or "negative" in fields:
            pos = norm(fields.get("positive", row["positive"]))
            neg = norm(fields.get("negative", row["negative"]))
            if not (pos or neg):
                raise ValueError("A prompt needs a positive or a negative text.")
            if pos != row["positive"] or neg != row["negative"]:
                imported = conn.execute("SELECT 1 FROM files WHERE prompt_id=? UNION SELECT 1 FROM generations WHERE prompt_id=? UNION SELECT 1 FROM prompt_workflows WHERE prompt_id=?",
                                        (pid, pid, pid)).fetchone()
                if imported or row["origin"] == "scan":
                    # Editing imported text makes a personal copy; provenance stays immutable.
                    copied = {"positive": pos, "negative": neg}
                    copy_id, _ = upsert_prompt(conn, copied, True,
                        title=vals.get("title", row["title"]), tags=vals.get("tags", row["tags"]),
                        notes=vals.get("notes", row["notes"]))
                    conn.execute("UPDATE prompts SET favorite=? WHERE id=?",
                                 (vals.get("favorite", row["favorite"]), copy_id))
                    return copy_id
                vals.update(positive=pos, negative=neg, hash=prompt_hash(pos, neg, json.loads(row["extra"])))

        if vals and any(vals.get(k, row[k]) != row[k] for k in ("title", "positive", "negative", "tags", "notes")):
            _record_version(conn, pid, row)

        vals["updated_at"] = time.time()
        try:
            conn.execute(f"UPDATE prompts SET {','.join(k + '=?' for k in vals)} WHERE id=?", (*vals.values(), pid))
        except sqlite3.IntegrityError:
            raise ValueError("Another prompt in the library already has this exact text.")
        return pid


def prompt_versions(pid):
    with db() as conn:
        if not conn.execute("SELECT 1 FROM prompts WHERE id=?", (pid,)).fetchone():
            raise KeyError(pid)
        return [dict(r) for r in conn.execute(
            "SELECT id,prompt_id,title,positive,negative,tags,notes,created_at FROM prompt_versions WHERE prompt_id=? ORDER BY id DESC",
            (pid,))]


def restore_prompt_version(pid, version_id):
    with db() as conn:
        row = conn.execute("SELECT * FROM prompts WHERE id=?", (pid,)).fetchone()
        if not row:
            raise KeyError(pid)
        version = conn.execute("SELECT * FROM prompt_versions WHERE id=? AND prompt_id=?", (version_id, pid)).fetchone()
        if not version:
            raise KeyError(version_id)
        _record_version(conn, pid, row)
        digest = prompt_hash(version["positive"], version["negative"], json.loads(row["extra"] or "[]"))
        try:
            conn.execute("""UPDATE prompts SET title=?,positive=?,negative=?,tags=?,notes=?,hash=?,updated_at=?
                WHERE id=?""",
                (version["title"], version["positive"], version["negative"], version["tags"], version["notes"],
                 digest, time.time(), pid))
        except sqlite3.IntegrityError:
            raise ValueError("Another prompt in the library already has this exact text.")
        return pid


def delete_prompt(pid):
    """Soft delete: keeps the row so a rescan doesn't bring the prompt back."""
    with db() as conn:
        conn.execute("UPDATE prompts SET deleted=1, updated_at=? WHERE id=?", (time.time(), pid))


# --------------------------------------------------------------------------- #
# Scanner helpers
# --------------------------------------------------------------------------- #

def known_files(root=None):
    with db() as conn:
        return {r["path"]: dict(r) for r in conn.execute("SELECT * FROM files WHERE root=?", (root or output_root(),))}


def record_file(conn, path, prompt_id, mtype, mtime, size, root=None,
                state="imported", error=None, result=None, workflow_id=None):
    root = root or output_root()
    old = conn.execute("SELECT * FROM files WHERE root=? AND path=?", (root, path)).fetchone()
    # A transient failure must not detach a previously imported prompt.
    if prompt_id is None and old and state in ("failed", "deferred"):
        prompt_id = old["prompt_id"]
    attempts = 0
    if state == "failed":
        attempts = (old["attempts"] if old and old["status"] == "failed" and old["mtime"] == mtime and old["size"] == size else 0) + 1
    retry_at = time.time() + min(3600, 5 * 2 ** min(attempts - 1, 10)) if state == "failed" else 0
    conn.execute("""INSERT OR REPLACE INTO files
        (root,path,prompt_id,media_type,mtime,size,status,error,extractor,attempts,retry_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (root,path,prompt_id,mtype,mtime,size,state,error,EXTRACTOR_VERSION,attempts,retry_at))
    if prompt_id and (result or workflow_id):
        from . import library
        aid = library.asset(conn, root, path, mtime, size, mtype, True)
        conn.execute("""INSERT OR IGNORE INTO generations
            (prompt_id,root,path,mtime,size,extractor,snapshot,created_at,asset_id) VALUES (?,?,?,?,?,?,?,?,?)""",
            (prompt_id,root,path,mtime,size,EXTRACTOR_VERSION,json.dumps(result or {}),time.time(),aid))
        library.link_workflow(conn, prompt_id, workflow_id, aid)
    if old and old["prompt_id"] and prompt_id != old["prompt_id"]:
        previous = conn.execute("SELECT * FROM prompts WHERE id=?", (old["prompt_id"],)).fetchone()
        if previous:
            # Keep annotations on the corrected entry as well as on the archived source record.
            for key in ("title", "tags", "notes"):
                if previous[key]:
                    conn.execute(f"UPDATE prompts SET {key}=? WHERE id=? AND {key}=''", (previous[key],prompt_id))
            if previous["favorite"]:
                conn.execute("UPDATE prompts SET favorite=1 WHERE id=?", (prompt_id,))
            remaining = conn.execute("SELECT 1 FROM files WHERE prompt_id=?", (previous["id"],)).fetchone()
            repair = (old["mtime"], old["size"]) == (mtime, size) and old["extractor"] < EXTRACTOR_VERSION
            if repair and not remaining and previous["origin"] == "scan" and not any(previous[k] for k in ("title","tags","notes","favorite")):
                conn.execute("UPDATE prompts SET deleted=1 WHERE id=?", (previous["id"],))


def finish_scan(seen_paths, root=None, complete=True):
    """An inaccessible subtree must not make its files appear deleted."""
    if not complete:
        return
    with db() as conn:
        conn.execute("CREATE TEMP TABLE seen(path TEXT PRIMARY KEY)")
        conn.executemany("INSERT OR IGNORE INTO seen VALUES (?)", ((p,) for p in seen_paths))
        conn.execute("UPDATE files SET missing=CASE WHEN path IN (SELECT path FROM seen) THEN 0 ELSE 1 END WHERE root=?",
                     (root or output_root(),))


def generation_history(pid):
    with db() as conn:
        return [dict(r, snapshot=json.loads(r["snapshot"])) for r in conn.execute(
            "SELECT * FROM generations WHERE prompt_id=? ORDER BY created_at DESC", (pid,))]


def scan_report(root=None):
    with db() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT path,media_type,status,error,missing FROM files WHERE root=? ORDER BY path",
            (root or output_root(),))]


def paged_report(offset=0, limit=50, pid=None):
    with db() as conn:
        table, clause, args = ('files', 'root=?', (output_root(),)) if pid is None else ('generations', 'prompt_id=?', (pid,))
        order = 'path' if pid is None else 'created_at DESC,id DESC'
        total = conn.execute(f'SELECT COUNT(*) FROM {table} WHERE {clause}', args).fetchone()[0]
        items = [dict(r) for r in conn.execute(f'SELECT * FROM {table} WHERE {clause} ORDER BY {order} LIMIT ? OFFSET ?', (*args, limit, offset))]
        if pid is not None:
            for item in items:
                item['snapshot'] = json.loads(item['snapshot'])
        return {'total': total, 'items': items}


def cleanup_orphan_previews():
    """Reclaim previews from an import killed before its transaction committed."""
    from pathlib import Path
    with db() as conn:
        for folder, table in (('thumbs', 'prompts'), ('previews', 'assets')):
            for path in (Path(data_dir())/folder).glob('*.jpg'):
                identifier = path.stem
                if folder == 'thumbs':
                    if not identifier.isdecimal():
                        continue
                elif len(identifier) != 32 or any(c not in '0123456789abcdef' for c in identifier):
                    continue
                if not conn.execute(f'SELECT 1 FROM {table} WHERE id=?', (identifier,)).fetchone():
                    path.unlink(missing_ok=True)
                    invalidate_thumbs(path)


def thumb_path(pid):
    return os.path.join(data_dir(), "thumbs", f"{int(pid)}.jpg")


_thumb_cache = OrderedDict()
_thumb_lock = threading.Lock()


def invalidate_thumbs(path=None):
    with _thumb_lock:
        if path is None:
            _thumb_cache.clear()
        else:
            _thumb_cache.pop(str(path), None)


def valid_thumb(path):
    path = str(path)
    try:
        st = os.stat(path)
        fingerprint = (st.st_size, st.st_mtime_ns)
        with _thumb_lock:
            cached = _thumb_cache.get(path)
            if cached and cached[0] == fingerprint:
                _thumb_cache.move_to_end(path)
                return cached[1]
        from PIL import Image
        try:
            with Image.open(path) as image:
                valid = image.format == 'JPEG'
                if valid:
                    image.load()
        except Exception:
            valid = False
        with _thumb_lock:
            _thumb_cache[path] = (fingerprint, valid)
            _thumb_cache.move_to_end(path)
            while len(_thumb_cache) > 4096:
                _thumb_cache.popitem(last=False)
        return valid
    except OSError:
        invalidate_thumbs(path)
        return False


def _video_frame(src):
    """Decode one frame, trying PyAV first and FFmpeg when unavailable/unsupported."""
    errors = []
    try:
        from PIL import Image
        with Image.open(io.BytesIO(media_process.pyav('frame', src))) as image:
            return image.copy()
    except Exception as exc:
        errors.append(str(exc))
    if shutil.which("ffmpeg"):
        try:
            from PIL import Image
            result = media_process.run([
                "ffmpeg", "-nostdin", "-v", "error", "-threads", "1", "-i", os.path.abspath(src),
                "-map", "0:v:0", "-frames:v", "1", "-vf",
                "scale=256:256:force_original_aspect_ratio=decrease", "-threads", "1",
                "-f", "image2pipe", "-c:v", "mjpeg", "pipe:1"])
            with Image.open(io.BytesIO(result)) as image:
                return image.copy()
        except Exception as exc:
            errors.append(str(exc))
    else:
        errors.append("Video previews require PyAV or FFmpeg (ffmpeg); ffprobe alone cannot decode a preview")
    raise RuntimeError("; ".join(errors))


def ensure_thumb(pid, src, mtype="image", destination=None, extra_destinations=()):
    """Retain a preview independently of the source; return a diagnostic on failure."""
    destinations = [path for path in dict.fromkeys([destination or thumb_path(pid), *extra_destinations]) if not valid_thumb(path)]
    if not destinations:
        return None
    temporary = None
    try:
        from PIL import Image
        if mtype == "video":
            image = _video_frame(src)
        else:
            with Image.open(io.BytesIO(media_process.pyav('image_frame', src))) as decoded:
                image = decoded.copy()
        try:
            image.thumbnail((256, 256))
            encoded = io.BytesIO()
            with image.convert('RGB') as rgb:
                rgb.save(encoded, 'JPEG', quality=80)
            content = encoded.getvalue()
            for dst in destinations:
                with tempfile.NamedTemporaryFile(dir=os.path.dirname(dst), suffix='.jpg', delete=False) as output:
                    temporary = output.name
                    output.write(content)
                os.replace(temporary, dst)
                temporary = None
                invalidate_thumbs(dst)
        finally:
            image.close()
        return None
    except Exception as exc:
        return f"Thumbnail unavailable: {type(exc).__name__}: {exc}"
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #

def _like(term):
    return "%" + term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def _row(r):
    d = dict(r)
    d["extra"] = json.loads(d.get("extra") or "[]")
    d["meta"] = json.loads(d.get("meta") or "{}")
    d["media"] = [m for m in (d.get("media") or "").split(",") if m]
    path = thumb_path(d["id"])
    d["has_thumb"] = valid_thumb(path)
    try:
        d["thumb_version"] = str(os.stat(path).st_mtime_ns) if d["has_thumb"] else "0"
    except OSError:
        d["has_thumb"], d["thumb_version"] = False, "0"
    d.update(validation.safe_details(json.loads(d.pop("details", None) or "{}")))
    snapshot = json.loads(d.pop('representative', None) or '{}')
    if snapshot:
        d['meta'] = snapshot.get('meta') or {}
        d.update(validation.safe_details({k: snapshot.get(k) for k in ('warnings', 'provenance', 'stages')}))
    d.pop("hash", None)
    return d


def prompt_filter(search="", flt="all", collection=None, model="", lora="", sampler="",
                  scheduler="", seed="", resolution="", date_from=None, date_to=None):
    where, args = ["p.deleted=0"], []
    for term in search.split():
        where.append("(" + " OR ".join(f"p.{c} LIKE ? ESCAPE '\\'" for c in
                                       ("positive", "negative", "title", "tags", "notes", "extra")) + ")")
        args += [_like(term)] * 6
    if flt == "favorites":
        where.append("p.favorite=1")
    elif flt == "saved":
        where.append("p.origin='saved'")
    elif flt in ("image", "video", "audio"):
        where.append("EXISTS (SELECT 1 FROM files f WHERE f.prompt_id=p.id AND f.media_type=?)")
        args.append(flt)
    if collection:
        where.append("EXISTS (SELECT 1 FROM collection_prompts cp WHERE cp.prompt_id=p.id AND cp.collection_id=?)")
        args.append(collection)
    meta_filters = []
    for field, value in (("model", model), ("lora", lora), ("sampler", sampler),
                         ("scheduler", scheduler), ("seed", seed), ("resolution", resolution)):
        term = str(value or "").strip()
        if term:
            meta_filters.append((field, _like(term)))
    if meta_filters:
        meta_clauses = []
        meta_args = []
        for field, pattern in meta_filters:
            # Match the specific JSON key first to avoid cross-field false positives (e.g. sampler vs model).
            meta_clauses.append(
                f"CAST(COALESCE("
                f"json_extract(CASE WHEN json_valid(g.snapshot) THEN g.snapshot END, '$.meta.{field}'), "
                f"json_extract(CASE WHEN json_valid(p.meta) THEN p.meta END, '$.{field}'), "
                f"'' ) AS TEXT) LIKE ? ESCAPE '\\'"
            )
            meta_args.append(pattern)
        # Single LEFT JOINed subquery via EXISTS evaluates representative snapshot once for all active filters.
        where.append(
            "EXISTS (SELECT 1 FROM (SELECT (SELECT snapshot FROM generations "
            "WHERE prompt_id=p.id ORDER BY mtime DESC,id DESC LIMIT 1) AS snapshot) g "
            f"WHERE {' AND '.join(meta_clauses)})"
        )
        args += meta_args
    if date_from is not None:
        where.append("p.last_seen >= ?")
        args.append(float(date_from))
    if date_to is not None:
        where.append("p.last_seen <= ?")
        args.append(float(date_to))
    return " AND ".join(where), args


def iter_matching_ids(search="", flt="all", collection=None, **filters):
    clause, args = prompt_filter(search, flt, collection, **filters)
    with db() as conn:
        for row in conn.execute(f"SELECT p.id FROM prompts p WHERE {clause} ORDER BY p.id", args):
            yield row[0]


def matching_ids(search="", flt="all", collection=None, **filters):
    return list(iter_matching_ids(search, flt, collection, **filters))


def list_prompts(search="", flt="all", sort="latest", offset=0, limit=50, collection=None,
                 model="", lora="", sampler="", scheduler="", seed="", resolution="",
                 date_from=None, date_to=None):
    clause, args = prompt_filter(search, flt, collection, model=model, lora=lora, sampler=sampler,
                                 scheduler=scheduler, seed=seed, resolution=resolution,
                                 date_from=date_from, date_to=date_to)
    order = {"oldest": "p.last_seen ASC", "added": "p.created_at DESC"}.get(sort, "p.last_seen DESC")
    with db() as conn:
        total = conn.execute(f"SELECT COUNT(*) FROM prompts p WHERE {clause}", args).fetchone()[0]
        rows = conn.execute(
            f"""SELECT p.*,
                   (SELECT details FROM prompt_details WHERE prompt_id=p.id) AS details,
                   (SELECT snapshot FROM generations WHERE prompt_id=p.id ORDER BY mtime DESC,id DESC LIMIT 1) AS representative,
                   (SELECT COUNT(*) FROM files f WHERE f.prompt_id=p.id) AS file_count,
                   (SELECT COUNT(*) FROM files f WHERE f.prompt_id=p.id AND f.missing=0) AS available_count,
                   (SELECT group_concat(DISTINCT f.media_type) FROM files f WHERE f.prompt_id=p.id) AS media
                FROM prompts p WHERE {clause} ORDER BY {order}, p.id DESC LIMIT ? OFFSET ?""",
            (*args, limit, offset)).fetchall()
    return {"total": total, "items": [_row(r) for r in rows]}


def _dir_size(path):
    total = 0
    if not os.path.isdir(path):
        return 0
    for root, _, names in os.walk(path):
        for name in names:
            try:
                total += os.path.getsize(os.path.join(root, name))
            except OSError:
                pass
    return total


def health(check_integrity=False):
    root = data_dir()
    db_file = _db_path or os.path.join(root, "library.db")
    size = lambda p: os.path.getsize(p) if os.path.exists(p) else 0
    with db() as conn:
        counts = {
            "prompts": conn.execute("SELECT COUNT(*) FROM prompts WHERE deleted=0").fetchone()[0],
            "deleted_prompts": conn.execute("SELECT COUNT(*) FROM prompts WHERE deleted=1").fetchone()[0],
            "generations": conn.execute("SELECT COUNT(*) FROM generations").fetchone()[0],
            "files": conn.execute("SELECT COUNT(*) FROM files").fetchone()[0],
            "missing_files": conn.execute("SELECT COUNT(*) FROM files WHERE missing=1").fetchone()[0],
            "orphan_files": conn.execute("SELECT COUNT(*) FROM files f WHERE f.prompt_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM prompts p WHERE p.id=f.prompt_id)").fetchone()[0],
            "versions": conn.execute("SELECT COUNT(*) FROM prompt_versions").fetchone()[0],
        }
        integrity = None
        fk_issues = None
        if check_integrity:
            integrity = conn.execute("PRAGMA integrity_check").fetchone()[0]
            fk_issues = len(conn.execute("PRAGMA foreign_key_check").fetchall())
    # Walk preview directories outside db._lock so large caches do not block library queries.
    result = {
        "database_bytes": size(db_file),
        "wal_bytes": size(db_file + "-wal"),
        "shm_bytes": size(db_file + "-shm"),
        "thumbs_bytes": _dir_size(os.path.join(root, "thumbs")),
        "previews_bytes": _dir_size(os.path.join(root, "previews")),
        "counts": counts,
        "lock": lock_stats(),
    }
    if check_integrity:
        result["integrity_check"] = integrity
        result["foreign_key_issues"] = fk_issues
    return result


def checkpoint_wal():
    with db() as conn:
        busy, log, checkpointed = conn.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchone()
    return {"busy": busy, "log": log, "checkpointed": checkpointed}


def reclaim_space():
    """Truncate WAL, VACUUM the database, and prune orphaned preview files."""
    from . import service
    db_file = _db_path or os.path.join(data_dir(), "library.db")
    size = lambda p: os.path.getsize(p) if os.path.exists(p) else 0
    with service.maintenance:
        before = size(db_file) + size(db_file + "-wal")
        with _lock:
            if _blocked_for_recovery:
                raise RecoveryRequired('Interrupted restore requires recovery before library access; restart ComfyUI')
            conn = sqlite3.connect(_db_path, timeout=30, isolation_level=None)
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                conn.execute("VACUUM")
            finally:
                conn.close()
        cleanup_orphan_previews()
        after = size(db_file) + size(db_file + "-wal")
    return {"before_bytes": before, "after_bytes": after, "reclaimed_bytes": max(0, before - after)}


def prompt_files(pid):
    with db() as conn:
        rows = conn.execute("SELECT root, path, media_type, mtime, missing, status, error FROM files WHERE prompt_id=? "
                            "ORDER BY missing ASC, mtime DESC", (pid,)).fetchall()
    return [dict(r, current_root=r["root"] == output_root()) for r in rows]
