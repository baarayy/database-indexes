#!/usr/bin/env python3
"""Measure every index in the lab, one at a time.

Writes results.json and copies the same figures into ../index.html.

Needs Python 3 and psql, nothing else. Connection settings come from the usual
PGHOST, PGPORT, PGUSER and PGPASSWORD variables; the database is "indexlab".

    psql -d indexlab -f sql/setup.sql
    python3 sql/measure.py

It creates and drops its own indexes. Page counts repeat closely from machine to
machine. Milliseconds do not, so compare them with each other, not with yours.
"""
import json
import pathlib
import statistics
import subprocess

DB = "indexlab"
RUNS = 7
# One process and no compilation, so that plans are easy to compare.
SETTINGS = "SET max_parallel_workers_per_gather = 0; SET jit = off; SET timezone = 'UTC';"

ONE_DAY = "created_at >= '2026-06-01' AND created_at < '2026-06-02'"

# id: (table, DDL, {name: query})
LAB = {
    "btree": ("orders", "CREATE INDEX demo ON orders (total)", {
        "equal": "SELECT * FROM orders WHERE total = 640.00",
        "range": "SELECT * FROM orders WHERE total BETWEEN 640.00 AND 640.20",
        "top": "SELECT * FROM orders ORDER BY total DESC LIMIT 5",
        "function": "SELECT * FROM orders WHERE total * 1.14 > 1139.80",
        "rewritten": "SELECT * FROM orders WHERE total > 1139.80 / 1.14",
    }),
    "composite": ("orders", "CREATE INDEX demo ON orders (customer_id, created_at)", {
        "both": "SELECT * FROM orders WHERE customer_id = 42 AND created_at >= '2026-06-01'",
        "latest": "SELECT * FROM orders WHERE customer_id = 42 ORDER BY created_at DESC LIMIT 3",
        "first": "SELECT * FROM orders WHERE customer_id = 42",
        "second": f"SELECT * FROM orders WHERE {ONE_DAY}",
    }),
    "covering": ("orders", "CREATE INDEX demo ON orders (customer_id) INCLUDE (total)", {
        "covered": "SELECT customer_id, total FROM orders WHERE customer_id = 42",
        "extra": "SELECT customer_id, total, status FROM orders WHERE customer_id = 42",
        "included": "SELECT customer_id, total FROM orders WHERE total = 640.00",
    }),
    "partial": ("orders", "CREATE INDEX demo ON orders (created_at) WHERE status = 'pending'", {
        "oldest": "SELECT * FROM orders WHERE status = 'pending' ORDER BY created_at LIMIT 5",
        "day": f"SELECT * FROM orders WHERE status = 'pending' AND {ONE_DAY}",
        "other": f"SELECT * FROM orders WHERE status = 'paid' AND {ONE_DAY}",
        "nostatus": f"SELECT * FROM orders WHERE {ONE_DAY}",
    }),
    "expression": ("orders", "CREATE INDEX demo ON orders (lower(email))", {
        "lower": "SELECT * FROM orders WHERE lower(email) = 'user42@example.com'",
        "plain": "SELECT * FROM orders WHERE email = 'User42@Example.com'",
    }),
    "hash": ("orders", "CREATE INDEX demo ON orders USING hash (tracking_code)", {
        "equal": "SELECT * FROM orders WHERE tracking_code = md5('4217')",
        "prefix": "SELECT * FROM orders WHERE tracking_code LIKE 'abc12%'",
        "sort": "SELECT * FROM orders ORDER BY tracking_code LIMIT 5",
    }),
    "gin": ("orders", "CREATE INDEX demo ON orders USING gin (items)", {
        "contains": "SELECT * FROM orders WHERE items @> ARRAY['teapot']",
        "both": "SELECT * FROM orders WHERE items @> ARRAY['item-7', 'item-9']",
        "any": "SELECT * FROM orders WHERE 'teapot' = ANY (items)",
    }),
    "gist": ("bookings", "ALTER TABLE bookings ADD CONSTRAINT demo EXCLUDE USING gist (room_id WITH =, during WITH &&)", {
        "overlap": "SELECT * FROM bookings WHERE room_id = 7 AND during && tstzrange('2026-06-10 08:00+00', '2026-06-10 18:00+00')",
        "function": "SELECT * FROM bookings WHERE upper(during) < '2026-01-01 02:00+00'",
    }),
    "brin": ("orders", "CREATE INDEX demo ON orders USING brin (created_at)", {
        "day": f"SELECT * FROM orders WHERE {ONE_DAY}",
        "sort": "SELECT * FROM orders ORDER BY created_at LIMIT 5",
    }),
    "brin_random": ("orders", "CREATE INDEX demo ON orders USING brin (total)", {
        "range": "SELECT * FROM orders WHERE total BETWEEN 640.00 AND 640.20",
    }),
    # Built only to compare sizes and speed with the entries above.
    "btree_created": ("orders", "CREATE INDEX demo ON orders (created_at)", {
        "day": f"SELECT * FROM orders WHERE {ONE_DAY}",
        "pending_day": f"SELECT * FROM orders WHERE status = 'pending' AND {ONE_DAY}",
    }),
    "btree_tracking": ("orders", "CREATE INDEX demo ON orders (tracking_code)", {
        "equal": "SELECT * FROM orders WHERE tracking_code = md5('4217')",
    }),
    "btree_customer": ("orders", "CREATE INDEX demo ON orders (customer_id)", {
        "covered": "SELECT customer_id, total FROM orders WHERE customer_id = 42",
    }),
}


def psql(sql):
    out = subprocess.run(["psql", "-X", "-q", "-A", "-t", "-v", "ON_ERROR_STOP=1", "-d", DB],
                         input=SETTINGS + sql, capture_output=True, text=True)
    if out.returncode:
        raise SystemExit(f"{sql}\n{out.stderr}")
    return out.stdout.strip()


def explain(query, settings="", runs=RUNS):
    """Median execution time of several warm runs, plus plan and pages read."""
    plan = f"EXPLAIN (ANALYZE, BUFFERS, TIMING OFF, FORMAT JSON) {query};"
    text = psql(settings + f"{plan[:-1]} \\g /dev/null\n" + plan * runs)
    decoder, pos, plans = json.JSONDecoder(), 0, []
    while pos < len(text):
        value, pos = decoder.raw_decode(text, pos)
        plans.append(value[0])
        while pos < len(text) and text[pos].isspace():
            pos += 1
    top = plans[-1]["Plan"]
    nodes, node = [], top
    while node:
        nodes.append(node["Node Type"])
        node = (node.get("Plans") or [None])[0]
    return {
        "ms": round(statistics.median(p["Execution Time"] for p in plans), 3),
        "pages": top["Shared Hit Blocks"] + top["Shared Read Blocks"],
        "rows": top["Actual Rows"],
        "plan": nodes,
    }


def drop(table):
    psql(f"ALTER TABLE {table} DROP CONSTRAINT IF EXISTS demo; DROP INDEX IF EXISTS demo;")


def build(table, ddl):
    drop(table)
    ms = float(psql(f"SELECT clock_timestamp() AS t \\gset\n{ddl};"
                    "SELECT extract(epoch FROM clock_timestamp() - :'t') * 1000;"))
    psql(f"VACUUM ANALYZE {table};")
    return round(ms)


def measure_lab():
    results = {}
    for name, (table, ddl, queries) in LAB.items():
        drop(table)
        before = {q: explain(sql) for q, sql in queries.items()}
        built = build(table, ddl)
        size = int(psql("SELECT pg_relation_size('demo');"))
        results[name] = {
            "ddl": ddl, "build_ms": built, "size_kb": size // 1024,
            "queries": {q: {"sql": sql, "without": before[q], "with": explain(sql)}
                        for q, sql in queries.items()},
        }
        drop(table)
        print(f"{name:15} {size / 1024 / 1024:8.2f} MB  {built:6} ms")
    return results


def measure_selectivity():
    """Same query, more and more matching rows: when does the planner stop using the index?"""
    build("orders", "CREATE INDEX demo ON orders (total)")
    out = []
    for percent in (0.01, 0.1, 0.5, 1, 2, 5, 10, 20, 30, 40, 50, 75):
        query = f"SELECT * FROM orders WHERE total < {5 + 995 * percent / 100:.2f}"
        out.append({
            "percent": percent,
            "chosen": explain(query),
            "index": explain(query, "SET enable_seqscan = off; SET enable_bitmapscan = off;"),
            "bitmap": explain(query, "SET enable_seqscan = off; SET enable_indexscan = off;"),
            "table": explain(query, "SET enable_indexscan = off; SET enable_bitmapscan = off;"),
        })
        print(f"{percent:5}%  {out[-1]['chosen']['plan'][0]}")
    drop("orders")
    return out


def measure_writes():
    """Time to insert 100,000 orders into a copy of the table that has some indexes already."""
    columns = ["customer_id", "total", "created_at", "lower(email)", "tracking_code",
               "status", "customer_id, created_at", "email"]
    cases = [(f"{n} B-tree", [f"({c})" for c in columns[:n]]) for n in range(9)]
    cases += [("1 hash", ["USING hash (tracking_code)"]), ("1 GIN", ["USING gin (items)"]),
              ("1 BRIN", ["USING brin (created_at)"])]
    out = {}
    for name, indexes in cases:
        psql("DROP TABLE IF EXISTS copy; CREATE TABLE copy AS SELECT * FROM orders;"
             + "".join(f"CREATE INDEX ON copy {i};" for i in indexes) + "VACUUM ANALYZE copy; CHECKPOINT;")
        times = []
        for run in range(3):
            shift = (run + 1) * 1000000
            times.append(float(psql(
                "SELECT clock_timestamp() AS t \\gset\n"
                "INSERT INTO copy SELECT id + %d, 1 + (id * 7919 %% 50000), email, status, "
                "1005 - total, items, md5((id + %d)::text), created_at + interval '%d years' "
                "FROM orders WHERE id <= 100000;"
                "SELECT extract(epoch FROM clock_timestamp() - :'t') * 1000;" % (shift, shift, run + 1))))
        out[name] = round(statistics.median(times))
        print(f"{name:10} {out[name]:6} ms")
    psql("DROP TABLE copy;")
    return out


if __name__ == "__main__":
    results = {
        "version": psql("SHOW server_version;").split()[0],
        "table_pages": int(psql("SELECT pg_relation_size('orders') / 8192;")),
        "lab": measure_lab(),
        "selectivity": measure_selectivity(),
        "writes": measure_writes(),
    }
    path = pathlib.Path(__file__).with_name("results.json")
    path.write_text(json.dumps(results, indent=1) + "\n")
    page = path.parent.parent / "index.html"
    start, end = "/*results*/", "/*end*/"
    head, rest = page.read_text().split(start)
    page.write_text(head + start + json.dumps(results, separators=(",", ":")) + end + rest.split(end)[1])
    print("Updated", path.name, "and", page.name)
