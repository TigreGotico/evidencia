"""What each added document costs a file store, with and without an embedder.

    python scripts/ingest_bench.py benchmarks/ingest-json-store.json

Documents of random words, which do not compress, are added one at a time to a collection that is saved after each
add, and each add is followed by a search for a word that only that document holds. Per block of documents the
result holds the bytes read and written (rchar and wchar of /proc/self/io), the CPU time and the wall time, the add
and the search apart. The embedder gives random unit vectors, so it needs no model and costs little. A run that
reaches the time limit stops and says how many documents it added.
"""
import argparse
import json
import platform
import random
import string
import tempfile
import time
import zlib
from pathlib import Path

import numpy as np

from evidencia import Collection
from evidencia.store import Store
from retrieval_eval import code_sha

WIDTH = 256


def embed(texts):
    rows = np.stack([np.random.default_rng(zlib.crc32(t.encode())).standard_normal(WIDTH) for t in texts])
    return (rows / np.linalg.norm(rows, axis=1, keepdims=True)).astype(np.float32)


def counters():
    """rchar, wchar, CPU and wall clock, and the bytes that this read of the counters adds to rchar after them."""
    data = Path("/proc/self/io").read_bytes()
    io = dict(line.split(b": ") for line in data.splitlines())
    return np.array([int(io[b"rchar"]), int(io[b"wchar"]), time.process_time(), time.perf_counter()]), len(data)


def since(before, after):
    """What happened between two ``counters()``, without the read of the counters themselves."""
    delta = after[0] - before[0]
    delta[0] -= before[1]
    return delta


def run(path, docs, words, block, limit, embedder=None):
    rng = random.Random(0)

    def word(length):
        return "".join(rng.choices(string.ascii_lowercase, k=length))

    store = Store(path, "random" if embedder else None, WIDTH if embedder else None)
    collection = Collection("bench", embed=embedder)
    blocks, start, added = [], time.monotonic(), 0
    add = search = np.zeros(4)
    while added < docs and time.monotonic() - start < limit:
        rare = word(16)
        text = " ".join([rare] + [word(rng.randint(4, 10)) for _ in range(words - 1)])
        source = f"doc{added}"
        before = counters()
        collection.add(text, source)
        store.save(collection)
        between = counters()
        hits = collection.search(rare, 8)
        after = counters()
        if source not in [hit.source for hit in hits]:
            raise SystemExit(f"the search after {source} did not find it")
        add, search, added = add + since(before, between), search + since(between, after), added + 1
        if added % block == 0 or added == docs or time.monotonic() - start >= limit:
            n = added - sum(b["documents"] for b in blocks)
            blocks.append({"documents": n, "through": added, **{
                name: {"read_bytes": int(t[0]), "written_bytes": int(t[1]), "cpu_s": round(t[2], 4),
                       "wall_s": round(t[3], 4), "wall_ms_per_document": round(1000 * t[3] / n, 3)}
                for name, t in (("add", add.tolist()), ("search", search.tolist()))}})
            add = search = np.zeros(4)
    return {"documents_added": added, "complete": added == docs, "seconds": round(time.monotonic() - start, 1),
            "blocks": blocks}


def main(out, docs, words, block, limit):
    sha = code_sha()
    with tempfile.TemporaryDirectory() as tmp:
        # one add first, so that imports made at first use are not counted
        run(Path(tmp) / "warm", 1, words, 1, limit, embed)
        runs = {name: run(Path(tmp) / name, docs, words, block, limit, embedder)
                for name, embedder in (("lexical", None), ("hybrid", embed))}
    result = {"code_sha": sha, "store": "json", "python": platform.python_version(),
              "documents": docs, "words_per_document": words, "vector_width": WIDTH, "time_limit_s": limit,
              "runs": runs}
    Path(out).write_text(json.dumps(result, indent=1) + "\n", encoding="utf-8")
    for name, r in runs.items():
        print(f"{name}: {r['documents_added']} of {docs} documents in {r['seconds']} s"
              + ("" if r["complete"] else " (STOPPED at the time limit)"))
        for b in (r["blocks"][0], r["blocks"][-1]):
            print(f"  block through {b['through']}: add {b['add']}\n  search {b['search']}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("out", help="the results file to write")
    parser.add_argument("--docs", type=int, default=1000)
    parser.add_argument("--words", type=int, default=30, help="words in each document")
    parser.add_argument("--block", type=int, default=100, help="documents per reported block")
    parser.add_argument("--limit", type=float, default=140, help="seconds after which each run stops")
    main(**vars(parser.parse_args()))
