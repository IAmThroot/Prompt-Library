"""Benchmark Prompt Library search latency on a disposable temporary database.

Usage:
    python3 tools/bench_search.py --count 10000
"""
import argparse
import importlib
import json
import sys
import tempfile
import time
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def load_package(user_dir, output_dir):
    pkg = types.ModuleType("_bench_pl")
    pkg.__path__ = [str(ROOT)]
    sys.modules[pkg.__name__] = pkg
    folders = types.ModuleType("folder_paths")
    folders.get_user_directory = lambda: user_dir
    folders.get_output_directory = lambda: output_dir
    sys.modules["folder_paths"] = folders
    db = importlib.import_module(pkg.__name__ + ".db")
    db.init()
    return db


def populate(db, count):
    now = time.time()
    models = ("flux_dev.safetensors", "sdxl_base.safetensors", "ltx_video.safetensors", "moss_image.safetensors")
    samplers = ("euler", "dpmpp_2m", "uni_pc")
    rows = []
    for i in range(count):
        meta = json.dumps({
            "model": models[i % len(models)],
            "sampler": samplers[i % len(samplers)],
            "seed": 1000 + (i % 500),
            "resolution": "1024x1024" if i % 2 == 0 else "1280x720",
        })
        rows.append((
            f"hash-{i}",
            f"Sample title {i}",
            f"cinematic portrait lighting subject_{i % 200} detailed texture",
            "blurry low quality watermark",
            "[]",
            meta,
            f"tag{i % 25},bench",
            "",
            1 if i % 10 == 0 else 0,
            0,
            "scan",
            now - i,
            now - i,
            now - i,
        ))
    with db.db() as conn:
        conn.executemany(
            """INSERT INTO prompts(hash,title,positive,negative,extra,meta,tags,notes,favorite,deleted,origin,created_at,updated_at,last_seen)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            rows,
        )


def time_query(label, fn):
    start = time.perf_counter()
    result = fn()
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    print(f"{label:32s} {elapsed_ms:8.2f} ms  (total={result['total']})")


def main():
    parser = argparse.ArgumentParser(description="Benchmark search performance on a temp library.")
    parser.add_argument("--count", type=int, default=10000, help="Number of synthetic prompts to insert")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        db = load_package(tmp, tmp)
        start = time.perf_counter()
        populate(db, args.count)
        print(f"Populated {args.count} prompts in {(time.perf_counter() - start):.2f}s")
        time_query("Unfiltered page 1", lambda: db.list_prompts(limit=50))
        time_query("Text search (common)", lambda: db.list_prompts(search="cinematic", limit=50))
        time_query("Text search (selective)", lambda: db.list_prompts(search="subject_42", limit=50))
        time_query("Metadata filter (model)", lambda: db.list_prompts(model="flux_dev", limit=50))
        time_query("Metadata filter (seed)", lambda: db.list_prompts(seed="1042", limit=50))
        time_query("Combined text + meta", lambda: db.list_prompts(search="portrait", sampler="dpmpp_2m", limit=50))
        print("Lock stats:", db.lock_stats())


if __name__ == "__main__":
    main()
