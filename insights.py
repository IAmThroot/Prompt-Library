"""Read-only prompt similarity, duplicate detection, and side-by-side comparison."""
import difflib
import heapq
import json
import re
from collections import defaultdict

from . import db

_TOKEN_RE = re.compile(r"[a-z0-9]+")
MAX_DIFF_CHARS = 32768
MAX_EVALUATED_PAIRS = 50000


def _tokens(text):
    return set(_TOKEN_RE.findall((text or "").lower()))


def _jaccard(left, right):
    if not left and not right:
        return 1.0
    if not left or not right:
        return 0.0
    union = len(left | right)
    return len(left & right) / union if union else 0.0


def _norm_text(text):
    return " ".join((text or "").lower().split())


def _load_entry(conn, pid):
    row = conn.execute(
        """SELECT p.id, p.title, p.positive, p.negative, p.extra, p.meta, p.tags, p.notes,
                  p.origin, p.favorite, p.created_at, p.updated_at, p.last_seen,
                  (SELECT snapshot FROM generations WHERE prompt_id=p.id ORDER BY mtime DESC, id DESC LIMIT 1) AS representative
             FROM prompts p WHERE p.id=? AND p.deleted=0""",
        (pid,),
    ).fetchone()
    if not row:
        raise KeyError(pid)
    data = dict(row)
    data["extra"] = json.loads(data.get("extra") or "[]")
    meta = json.loads(data.get("meta") or "{}")
    snapshot = json.loads(data.pop("representative", None) or "{}")
    if snapshot and snapshot.get("meta"):
        meta = snapshot["meta"]
    data["meta"] = meta if isinstance(meta, dict) else {}
    return data


def _diff_lines(left, right):
    left_s = left or ""
    right_s = right or ""
    truncated = len(left_s) > MAX_DIFF_CHARS or len(right_s) > MAX_DIFF_CHARS
    lines = list(difflib.unified_diff(
        left_s[:MAX_DIFF_CHARS].splitlines(), right_s[:MAX_DIFF_CHARS].splitlines(),
        fromfile="left", tofile="right", lineterm="", n=2))
    return lines[:500], truncated or len(lines) > 500


def compare_entries(left_id, right_id):
    """Compare two library entries across prompt text, tags, and metadata settings."""
    with db.db() as conn:
        left = _load_entry(conn, left_id)
        right = _load_entry(conn, right_id)
    meta_keys = sorted(set(left["meta"]) | set(right["meta"]))
    meta_diff = []
    for key in meta_keys:
        lv, rv = left["meta"].get(key), right["meta"].get(key)
        meta_diff.append({"key": key, "left": lv, "right": rv, "changed": lv != rv})
    pos_sim = _jaccard(_tokens(left["positive"]), _tokens(right["positive"]))
    neg_sim = _jaccard(_tokens(left["negative"]), _tokens(right["negative"]))
    pos_diff, pos_trunc = _diff_lines(left["positive"], right["positive"])
    neg_diff, neg_trunc = _diff_lines(left["negative"], right["negative"])
    return {
        "left": left,
        "right": right,
        "similarity": {"positive": round(pos_sim, 3), "negative": round(neg_sim, 3)},
        "positive_diff": pos_diff,
        "negative_diff": neg_diff,
        "diff_truncated": pos_trunc or neg_trunc,
        "meta_diff": meta_diff,
        "tags_changed": left["tags"] != right["tags"],
    }


def _push_top(heap, limit, item):
    key = (item["similarity"], -item["left_id"], -item["right_id"], item)
    if len(heap) < limit:
        heapq.heappush(heap, key)
    elif key > heap[0]:
        heapq.heapreplace(heap, key)


def find_duplicates(threshold=0.75, limit=50, scan_limit=500):
    """Find exact duplicates, near-duplicate prompt pairs, and shared-seed groups.

    An exact normalized-text pass runs first so duplicates made solely of
    frequent tokens are never missed. Candidate comparisons and retained results
    are bounded to keep CPU and memory predictable on large libraries.
    """
    threshold = max(0.3, min(1.0, float(threshold)))
    limit = max(1, min(200, int(limit)))
    scan_limit = max(2, min(2000, int(scan_limit)))
    with db.db() as conn:
        rows = conn.execute(
            """SELECT p.id, p.title, p.positive, p.negative, p.meta, p.last_seen,
                      (SELECT snapshot FROM generations WHERE prompt_id=p.id ORDER BY mtime DESC, id DESC LIMIT 1) AS representative
                 FROM prompts p WHERE p.deleted=0
                 ORDER BY p.last_seen DESC, p.id DESC LIMIT ?""",
            (scan_limit,),
        ).fetchall()
    entries = []
    exact_groups = defaultdict(list)
    seeds = defaultdict(list)
    for idx, row in enumerate(rows):
        pos = row["positive"] or ""
        neg = row["negative"] or ""
        exact_groups[(_norm_text(pos), _norm_text(neg))].append(idx)
        tokens = _tokens(pos + " " + neg)
        meta = json.loads(row["meta"] or "{}")
        snapshot = json.loads(row["representative"] or "{}")
        if snapshot and snapshot.get("meta"):
            meta = snapshot["meta"]
        seed = meta.get("seed") if isinstance(meta, dict) else None
        if seed not in (None, "", 0, "0"):
            seeds[str(seed)].append({"id": row["id"], "title": row["title"] or pos[:80] or f"#{row['id']}"})
        entries.append({
            "id": row["id"],
            "title": row["title"] or pos[:80] or neg[:80] or f"Prompt #{row['id']}",
            "tokens": tokens,
        })

    seen_pairs = set()
    top_pairs = []
    evaluated = 0
    truncated = False

    # Pass 1: exact normalized text matches (never skipped due to frequent tokens).
    for group in exact_groups.values():
        if len(group) < 2:
            continue
        for i in range(len(group)):
            a = group[i]
            for j in range(i + 1, len(group)):
                b = group[j]
                key = (a, b) if a < b else (b, a)
                if key in seen_pairs:
                    continue
                seen_pairs.add(key)
                left, right = entries[key[0]], entries[key[1]]
                _push_top(top_pairs, limit, {
                    "left_id": left["id"],
                    "left_title": left["title"],
                    "right_id": right["id"],
                    "right_title": right["title"],
                    "similarity": 1.0,
                    "exact": True,
                })

    # Pass 2: token-pruned near-duplicate candidate search with bounded work.
    by_token = defaultdict(list)
    for idx, entry in enumerate(entries):
        for tok in entry["tokens"]:
            by_token[tok].append(idx)

    for indices in by_token.values():
        if truncated:
            break
        if len(indices) > 100:
            continue
        for i in range(len(indices)):
            a = indices[i]
            for j in range(i + 1, len(indices)):
                b = indices[j]
                key = (a, b) if a < b else (b, a)
                if key in seen_pairs:
                    continue
                if evaluated >= MAX_EVALUATED_PAIRS:
                    truncated = True
                    break
                seen_pairs.add(key)
                evaluated += 1
                ta, tb = entries[key[0]]["tokens"], entries[key[1]]["tokens"]
                if not ta and not tb:
                    continue
                min_len, max_len = (len(ta), len(tb)) if len(ta) <= len(tb) else (len(tb), len(ta))
                if max_len and (min_len / max_len) < threshold:
                    continue
                score = _jaccard(ta, tb)
                if score >= threshold:
                    left, right = entries[key[0]], entries[key[1]]
                    _push_top(top_pairs, limit, {
                        "left_id": left["id"],
                        "left_title": left["title"],
                        "right_id": right["id"],
                        "right_title": right["title"],
                        "similarity": round(score, 3),
                        "exact": score == 1.0,
                    })
            if truncated:
                break

    pairs = [item[3] for item in sorted(top_pairs, key=lambda x: (-x[0], -x[1], -x[2]))]
    shared_seeds = [
        {"seed": seed, "prompts": items}
        for seed, items in seeds.items()
        if len(items) > 1
    ]
    shared_seeds.sort(key=lambda item: (-len(item["prompts"]), item["seed"]))
    return {
        "scanned": len(entries),
        "threshold": threshold,
        "truncated": truncated,
        "pairs": pairs,
        "shared_seeds": shared_seeds[:limit],
    }


def merge_duplicates(keep_id, remove_id, relink=True):
    """Merge tags, notes, collections, title, favorite, and optional provenance into keep_id, then hide remove_id."""
    import time
    if keep_id == remove_id:
        raise ValueError("Choose two different prompts to merge")
    with db.db() as conn:
        keep = conn.execute("SELECT * FROM prompts WHERE id=? AND deleted=0", (keep_id,)).fetchone()
        remove = conn.execute("SELECT * FROM prompts WHERE id=? AND deleted=0", (remove_id,)).fetchone()
        if not keep:
            raise KeyError(keep_id)
        if not remove:
            raise KeyError(remove_id)
        # Snapshot keeper before mutating so a merge can be undone via version history.
        db._record_version(conn, keep_id, keep)
        # Merge deduplicated comma-separated tags preserving order.
        tag_items = []
        seen_tags = set()
        for raw in (keep["tags"] or "", remove["tags"] or ""):
            for tag in raw.split(","):
                cleaned = tag.strip()
                key = cleaned.lower()
                if cleaned and key not in seen_tags:
                    seen_tags.add(key)
                    tag_items.append(cleaned)
        notes = (keep["notes"] or "").strip()
        other_notes = (remove["notes"] or "").strip()
        if other_notes and other_notes != notes:
            notes = f"{notes}\n\n{other_notes}" if notes else other_notes
        title = (keep["title"] or "").strip() or (remove["title"] or "").strip()
        favorite = 1 if (keep["favorite"] or remove["favorite"]) else 0
        now = time.time()
        conn.execute(
            "UPDATE prompts SET title=?, tags=?, notes=?, favorite=?, updated_at=? WHERE id=?",
            (title, ", ".join(tag_items), notes, favorite, now, keep_id),
        )
        conn.execute(
            "INSERT OR IGNORE INTO collection_prompts(collection_id, prompt_id) "
            "SELECT collection_id, ? FROM collection_prompts WHERE prompt_id=?",
            (keep_id, remove_id),
        )
        conn.execute("DELETE FROM collection_prompts WHERE prompt_id=?", (remove_id,))
        if relink:
            conn.execute("UPDATE files SET prompt_id=? WHERE prompt_id=?", (keep_id, remove_id))
            conn.execute("UPDATE generations SET prompt_id=? WHERE prompt_id=?", (keep_id, remove_id))
            conn.execute(
                "INSERT OR IGNORE INTO prompt_workflows(prompt_id, workflow_id) "
                "SELECT ?, workflow_id FROM prompt_workflows WHERE prompt_id=?",
                (keep_id, remove_id),
            )
            conn.execute("DELETE FROM prompt_workflows WHERE prompt_id=?", (remove_id,))
        conn.execute("UPDATE prompts SET deleted=1, updated_at=? WHERE id=?", (now, remove_id))
    return {"keep_id": keep_id, "removed_id": remove_id, "relinked": bool(relink)}
