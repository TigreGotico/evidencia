"""Build the index of one GTFS feed and print its size, build time and memory.

    python scripts/gtfs_index.py cp
    python scripts/gtfs_index.py metro-lisboa feed.zip     # a zip already on disk

One feed per run: the peak memory is that of the process.
"""
from __future__ import annotations

import resource
import sys
import time
from pathlib import Path

from evidencia.sources import build_sources


def main(name: str, path: str | None = None):
    source = build_sources([name], "evidencia (https://github.com/TigreGotico/evidencia)", frozenset(), "pt-PT", 10)[name]
    before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    start = time.monotonic()
    if path:
        data = Path(path).read_bytes()
    else:
        url = source.feed_url
        if "/api/3/action/package_show" in url:
            url = [r["url"] for r in source.get_json(url)["result"]["resources"] if r["url"].lower().endswith(".zip")][-1]
        data = source.download(url)[0]
    downloaded = time.monotonic()
    index = source.parse(data)
    built = time.monotonic()
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    departures = sum(map(len, index.departures))
    print(f"{name}: zip {len(data) / 1e6:.1f} MB, read in {downloaded - start:.1f} s, index built in "
          f"{built - downloaded:.1f} s, peak memory +{(peak - before) / 1024:.0f} MB")
    print(f"{len(index.names)} stations, {len(index.routes)} routes, {len(index.service)} trips, "
          f"{departures} departures ({departures * 8 / 1e6:.1f} MB), valid {index.start} to {index.end}")


if __name__ == "__main__":
    main(*sys.argv[1:])
