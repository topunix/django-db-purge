# Benchmarks

`bench_purge.py` measures the `db_purge` cron command on PostgreSQL, comparing
the old unbatched delete with batched deletes. It is run by hand and is not part
of CI. Numbers are reported, not gated.

## What it does

For each run it truncates `tests_samplerecord` (which has an index on
`created_at`, as a real table would), seeds 500,000 expired rows, and purges
them while a separate process inserts fresh rows at a fixed 50 per second.
Each run records:

- Total wall time of the purge.
- Rows deleted per second.
- Longest single transaction on the purge connection, sampled from
  `pg_stat_activity` every 2 ms (so it can undercount by a few milliseconds).
- Writer insert latency, p95 and max, over inserts that started during the
  purge only.

Runs: `unbatched` (the previous behavior, one `count()` and one
`queryset.delete()`, kept in the script as the baseline), then the real
command at `DB_PURGE_BATCH_SIZE` 100, 1000, and 10000. Each is repeated 3
times. The table shows the median of each metric, except writer max, which is
the worst value seen.

## How to run

```sh
pip install "psycopg[binary]"          # not a project dependency
createdb dbpurge_bench                 # or any empty database
export DBPURGE_TEST_DB_NAME=dbpurge_bench
export DBPURGE_TEST_DB_USER=postgres DBPURGE_TEST_DB_PASSWORD=postgres
export DBPURGE_TEST_DB_HOST=localhost DBPURGE_TEST_DB_PORT=5432
python benchmarks/bench_purge.py                 # all four runs
python benchmarks/bench_purge.py --runs 1000     # one run
```

The script drops and recreates `tests_samplerecord` in that database, so never
point it at a database you care about.

## Results

PostgreSQL 16.15, default configuration, local Unix socket, 4 vCPU Intel Xeon
2.1 GHz, 15 GB RAM, one machine for server, purger, and writer. Unbatched was
measured before the command was changed, batched after, same cluster.

| Run | Wall time (s) | Rows deleted/s | Longest txn (s) | Writer inserts | Writer p95 (ms) | Writer max (ms) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| unbatched | 0.19 | 2619240 | 0.168 | 10 | 4.09 | 5.63 |
| batch=100 | 14.4 | 34714 | 0.026 | 720 | 0.93 | 57.46 |
| batch=1000 | 3.79 | 132052 | 0.027 | 189 | 0.82 | 3.11 |
| batch=10000 | 2.99 | 167357 | 0.069 | 149 | 1.67 | 121.58 |

Reading the numbers:

- Unbatched finishes in about 0.19 s here, so its single transaction is short
  and only about 10 writer inserts overlapped it. Its writer figures rest on
  that small sample.
- On this setup batching costs throughput: 1000 is about 20 times slower in
  wall time than unbatched, 100 about 75 times. Batching shortens the longest
  transaction (about 0.17 s down to 0.03 s at 100 and 1000), but the unbatched
  transaction was not long to begin with on a fast local disk.
- 10000 has a longer transaction than 1000 and the worst writer max, with a
  single 121 ms outlier in one repeat (its other repeats were about 3 ms).
- Writer latency was not degraded by purging in any run in a way these
  repeats can distinguish from noise.
- 1000 is a reasonable tradeoff on transaction length, but these numbers do
  not show it is the best one. The default is left at 1000 for the maintainer
  to decide. Results on a slower disk or a larger, busier table may differ.
