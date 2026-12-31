# Database indexes lab

An interactive page that shows how PostgreSQL finds rows with each type of index, one page read at a time, next to real measurements on a million rows.

**Live:** https://baarayy.github.io/database-indexes/

To run it locally, open `index.html` in a browser. There is no build step and nothing to install.

## What it covers

| Index | Good for | Size on 1M rows |
| --- | --- | --- |
| B-tree | `=`, ranges, `ORDER BY` | 21 MB |
| Composite | Several columns together, in the right order | 30 MB |
| Covering | Answering a query without opening the table | 30 MB |
| Partial | A small, fixed slice of the rows | 240 KB |
| Expression | Searching through a function such as `lower(email)` | 8.5 MB |
| Hash | `=` on long values | 32 MB |
| GIN | Values inside arrays, JSONB and text | 9.5 MB |
| GiST | Overlaps, distances, no double bookings | 93 MB |
| BRIN | Huge tables that grow in order | 24 KB |

Every index comes with queries it can answer and at least one that it can't, or can only partly help with. It also shows when the planner ignores an index, and what each extra index costs on insert.

## Things to try

1. **B-tree, "Maths on the column":** the same index, made useless by `total * 1.14`.
2. **GIN, "= ANY":** the same question as "Contains teapot", written in a way the index can't answer.
3. **BRIN, "BRIN on total":** a 24 KB index that works for dates and does nothing for shuffled values.

## Reproduce the numbers

You need PostgreSQL 16 or later, `psql` and Python 3. For example, with Docker:

```bash
docker run --name indexlab -e POSTGRES_PASSWORD=lab -e POSTGRES_DB=indexlab -p 5432:5432 -d postgres:16
export PGHOST=localhost PGUSER=postgres PGPASSWORD=lab

psql -d indexlab -f sql/setup.sql   # 1M orders and 1M bookings
python3 sql/measure.py              # builds, measures and drops each index
```

The script writes `sql/results.json` and copies the same figures into `index.html`. The committed figures come from PostgreSQL 16.16 with `shared_buffers = 1GB`, on 2 CPU cores, with the data already in memory and parallel queries turned off. Each query time is the median of 7 runs and leaves out planning. Your times will differ, but the page counts should be close.

## How the code is laid out

- `index.html`: the whole page. `BUILD` creates each index from 36 rows, `LIST` describes the indexes and their queries, and `run` yields the pages a query reads.
- `sql/setup.sql`: the tables and the data.
- `sql/measure.py`: the measurements.
