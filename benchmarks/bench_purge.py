"""Benchmark the db_purge cron command on PostgreSQL, unbatched vs batched.

Run by hand, never in CI. See benchmarks/README.md for setup and usage.

Each run truncates the toy table, seeds 500,000 expired rows, then purges them
while a separate process inserts fresh rows at a fixed 50 per second. Per run
it records total wall time, rows deleted per second, the longest single
transaction on the purge connection, and writer insert latency (p95 and max).
"""

from __future__ import annotations

import argparse
import io
import json
import multiprocessing
import os
import statistics
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "tests.settings")
os.environ["DBPURGE_TEST_DB_ENGINE"] = "postgresql"
os.environ.setdefault("DBPURGE_TEST_DB_NAME", "dbpurge_bench")

import django  # noqa: E402  # settings env vars must be set before django is imported

django.setup()

from django.core.management import call_command  # noqa: E402  # after django.setup()
from django.db import connection, connections  # noqa: E402  # after django.setup()
from django.test import override_settings  # noqa: E402  # after django.setup()
from django.utils import timezone  # noqa: E402  # after django.setup()

from tests.models import SampleRecord  # noqa: E402  # after django.setup()

APP_NAME = "dbpurge-bench-purge"
SEED_ROWS = 500_000
WRITER_RATE = 50  # inserts per second
RETENTION_SECONDS = 3600
POLICY = {
    "app_name": "tests",
    "model_name": "SampleRecord",
    "time_based_column_name": "created_at",
    "data_retention_num_seconds": RETENTION_SECONDS,
}
TABLE = SampleRecord._meta.db_table


def conn_kwargs() -> dict[str, Any]:
    s = connections.databases["default"]
    return {
        "dbname": s["NAME"],
        "user": s["USER"],
        "password": s["PASSWORD"],
        "host": s["HOST"],
        "port": s["PORT"],
        "autocommit": True,
    }


def prepare_schema() -> None:
    """Create the toy table and a time-column index, as a real table would have."""
    with connection.cursor() as cur:
        cur.execute(f"DROP TABLE IF EXISTS {TABLE}")
    with connection.schema_editor() as editor:
        editor.create_model(SampleRecord)
    with connection.cursor() as cur:
        cur.execute(f"CREATE INDEX {TABLE}_created_at_idx ON {TABLE} (created_at)")


def seed() -> None:
    with connection.cursor() as cur:
        cur.execute(f"TRUNCATE {TABLE} RESTART IDENTITY")
        cur.execute(
            f"INSERT INTO {TABLE} (created_at, label) "
            "SELECT now() - interval '10 days' - (g * interval '1 second'), 'seed' "
            "FROM generate_series(1, %s) g",
            [SEED_ROWS],
        )
        cur.execute(f"VACUUM ANALYZE {TABLE}")
        cur.execute("CHECKPOINT")


def writer_main(start: Any, stop: Any, result_q: Any, kwargs: dict[str, Any]) -> None:
    """Insert one fresh row every 1/50 s on an absolute schedule, timing each."""
    import psycopg

    samples: list[tuple[float, float]] = []
    with psycopg.connect(**kwargs) as conn:
        start.wait()
        interval = 1.0 / WRITER_RATE
        next_at = time.perf_counter()
        while not stop.is_set():
            delay = next_at - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            t0 = time.perf_counter()
            conn.execute(
                f"INSERT INTO {TABLE} (created_at, label) VALUES (now(), 'writer')"
            )
            samples.append((t0, time.perf_counter() - t0))
            next_at += interval
    result_q.put(samples)


def monitor_main(stop: threading.Event, out: dict[str, float]) -> None:
    """Poll pg_stat_activity and track the longest open transaction of the purger.

    Polling means the true maximum can exceed the reported one by up to one
    poll interval (a few milliseconds).
    """
    import psycopg

    longest = 0.0
    with psycopg.connect(**conn_kwargs()) as conn:
        while not stop.is_set():
            row = conn.execute(
                "SELECT max(extract(epoch FROM clock_timestamp() - xact_start)) "
                "FROM pg_stat_activity WHERE application_name = %s "
                "AND xact_start IS NOT NULL",
                [APP_NAME],
            ).fetchone()
            if row and row[0] is not None:
                longest = max(longest, float(row[0]))
            time.sleep(0.002)
    out["longest_txn"] = longest


def run_unbatched() -> int:
    """The behavior before batching, kept verbatim as the baseline.

    One count() and one queryset.delete() for the whole policy.
    """
    cutoff = timezone.now() - timedelta(seconds=RETENTION_SECONDS)
    expired = SampleRecord.objects.filter(created_at__lte=cutoff)
    deleted: int = expired.count()
    expired.delete()
    return deleted


def run_batched(batch_size: int) -> int:
    out = io.StringIO()
    with override_settings(
        DB_PURGE_RETENTION_POLICIES=[POLICY], DB_PURGE_BATCH_SIZE=batch_size
    ):
        call_command("db_purge", stdout=out, no_color=True)
    for line in out.getvalue().splitlines():
        if line.startswith("Total number of deleted records:"):
            return int(line.rsplit(":", 1)[1])
    raise RuntimeError("db_purge printed no total")


def percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round(pct / 100 * (len(ordered) - 1))))
    return ordered[idx]


def summarize(repeats: list[dict[str, Any]]) -> dict[str, Any]:
    """Median of each metric across repeats, except writer max (the worst seen)."""
    out: dict[str, Any] = {"run": repeats[0]["run"], "repeats": len(repeats)}
    for key in repeats[0]:
        if key in ("run", "writer_max_ms"):
            continue
        out[key] = round(statistics.median(r[key] for r in repeats), 3)
    out["writer_max_ms"] = max(r["writer_max_ms"] for r in repeats)
    return out


def run_once(label: str, purge: Any) -> dict[str, Any]:
    seed()
    connection.close()
    connection.settings_dict["OPTIONS"] = {"application_name": APP_NAME}

    ctx = multiprocessing.get_context("spawn")
    start, wstop, result_q = ctx.Event(), ctx.Event(), ctx.Queue()
    writer = ctx.Process(
        target=writer_main, args=(start, wstop, result_q, conn_kwargs())
    )
    writer.start()
    mstop = threading.Event()
    mon: dict[str, float] = {}
    mthread = threading.Thread(target=monitor_main, args=(mstop, mon))
    mthread.start()
    start.set()
    time.sleep(1.0)  # let the writer reach steady state before purging

    t0 = time.perf_counter()
    deleted = purge()
    t1 = time.perf_counter()
    wall = t1 - t0

    wstop.set()
    samples = result_q.get()
    writer.join()
    mstop.set()
    mthread.join()

    with connection.cursor() as cur:
        cur.execute(
            f"SELECT count(*) FILTER (WHERE label = 'seed'), "
            f"count(*) FILTER (WHERE label = 'writer') FROM {TABLE}"
        )
        seed_left, writer_rows = cur.fetchone()
    if seed_left != 0 or deleted != SEED_ROWS:
        raise RuntimeError(
            f"{label}: expected {SEED_ROWS} deleted and 0 left, "
            f"got deleted={deleted} left={seed_left}"
        )
    if writer_rows != len(samples):
        raise RuntimeError(f"{label}: writer rows lost or purged unexpectedly")

    # perf_counter is CLOCK_MONOTONIC on Linux, shared across processes, so only
    # inserts that started inside the purge window count toward latency.
    latencies = [lat for started, lat in samples if t0 <= started <= t1]
    if not latencies:
        raise RuntimeError(f"{label}: no writer inserts landed during the purge")

    return {
        "run": label,
        "wall_s": round(wall, 2),
        "rows_per_s": round(deleted / wall),
        "longest_txn_s": round(mon["longest_txn"], 3),
        "writer_inserts": len(latencies),
        "writer_p95_ms": round(percentile(latencies, 95) * 1000, 2),
        "writer_max_ms": round(max(latencies) * 1000, 2),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--runs",
        nargs="+",
        default=["unbatched", "100", "1000", "10000"],
        help="'unbatched' or a batch size, e.g. 1000. Default: all four.",
    )
    parser.add_argument(
        "--repeat",
        type=int,
        default=3,
        help="Repeats per run. The table reports the median (worst case for max).",
    )
    args = parser.parse_args()

    prepare_schema()
    results = []
    for spec in args.runs:
        repeats = []
        for _ in range(args.repeat):
            if spec == "unbatched":
                res = run_once("unbatched", run_unbatched)
            else:
                size = int(spec)
                res = run_once(f"batch={size}", lambda size=size: run_batched(size))
            print(json.dumps(res), flush=True)
            repeats.append(res)
        results.append(summarize(repeats))

    print()
    print(
        "| Run | Wall time (s) | Rows deleted/s | Longest txn (s) "
        "| Writer inserts | Writer p95 (ms) | Writer max (ms) |"
    )
    print("| --- | ---: | ---: | ---: | ---: | ---: | ---: |")
    for r in results:
        print(
            f"| {r['run']} | {r['wall_s']} | {r['rows_per_s']} "
            f"| {r['longest_txn_s']} | {r['writer_inserts']:.0f} "
            f"| {r['writer_p95_ms']} | {r['writer_max_ms']} |"
        )


if __name__ == "__main__":
    main()
