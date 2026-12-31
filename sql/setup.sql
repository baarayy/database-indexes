-- One million orders and one million bookings, the same every time.
-- Run in an empty database:  psql -d indexlab -f sql/setup.sql

CREATE EXTENSION IF NOT EXISTS btree_gist;   -- lets GiST index room_id next to a range

DROP TABLE IF EXISTS orders, bookings;
SELECT setseed(0.42);

CREATE TABLE orders (
    id            bigint PRIMARY KEY,
    customer_id   int           NOT NULL,   -- 50,000 customers, about 20 orders each
    email         text          NOT NULL,   -- mixed case, as people type it
    status        text          NOT NULL,   -- about 1% are pending
    total         numeric(8,2)  NOT NULL,   -- 5 to 1000, no relation to insert order
    items         text[]        NOT NULL,   -- product names, 1 to 4 per order
    tracking_code text          NOT NULL,   -- unique
    created_at    timestamptz   NOT NULL    -- grows with id, as in most real tables
);

INSERT INTO orders
SELECT id,
       c,
       'User' || c || '@Example.com',
       CASE WHEN random() < 0.01 THEN 'pending' ELSE 'paid' END,
       round((5 + random() * 995)::numeric, 2),
       CASE WHEN random() < 0.0005 THEN ARRAY['teapot'] ELSE '{}'::text[] END
           || ARRAY(SELECT 'item-' || (1 + floor(random() * 2000))::int
                    FROM generate_series(1, 1 + (id % 3))),
       md5(id::text),
       timestamptz '2026-01-01 00:00+00' + id * interval '31 seconds'
FROM (SELECT id, 1 + floor(random() * 50000)::int AS c
      FROM generate_series(1, 1000000) AS id) AS s;

-- 500 rooms, 2,000 bookings each, never overlapping inside a room.
CREATE TABLE bookings (
    id      bigint    PRIMARY KEY,
    room_id int       NOT NULL,
    during  tstzrange NOT NULL
);

INSERT INTO bookings
SELECT row_number() OVER (ORDER BY starts, room), room,
       tstzrange(starts, starts + interval '1 hour' + random() * interval '2 hours')
FROM (SELECT room, timestamptz '2026-01-01 00:00+00' + n * interval '4 hours'
                 + random() * interval '1 hour' AS starts
      FROM generate_series(1, 500) AS room, generate_series(0, 1999) AS n) AS s;

VACUUM ANALYZE orders;
VACUUM ANALYZE bookings;
