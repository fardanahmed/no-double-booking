# No double booking

Ten people want the same room at the same moment. I tried nine ways to let only one of them in, on PostgreSQL 18 and 19, 500 times each. Four of the nine let two people into one room.

| Way | Two people in one room, of 500 | One booking, alone |
|---|---|---|
| Look first, then save | 497 | 1.26 ms |
| Both in one statement (`WHERE NOT EXISTS`) | 480 | 0.95 ms |
| Look first, `REPEATABLE READ` | 497 | 1.28 ms |
| Unique index on the start time | 500 | 0.95 ms |
| Lock the room, then look | 0 | 1.54 ms |
| Look first, `SERIALIZABLE` | 0 | 1.26 ms |
| Unique quarter hours | 0 | 1.29 ms |
| Exclusion constraint | 0 | 0.99 ms |
| `WITHOUT OVERLAPS`, since PostgreSQL 18 | 0 | 1.00 ms |

The numbers are from PostgreSQL 19. Those from 18 are in [results.json](results.json): the same four let two people in. The same question for SurrealDB is [further down](#the-same-on-surrealdb-4).

**I would take the exclusion constraint.** It is one rule in the database, it can leave out cancelled bookings, and no program can forget it.

```sql
CREATE EXTENSION IF NOT EXISTS btree_gist;

ALTER TABLE bookings ADD CONSTRAINT one_at_a_time
EXCLUDE USING gist (room WITH =, tstzrange(starts, ends) WITH &&);
```

## What was measured

- Ten connections, 500 rooms, one round for each room. In every round the ten ask for one hour that starts at 10:00, 10:15, 10:30 or 10:45. Each of these overlaps all the others, so one booking is right.
- `SERIALIZABLE` lets nobody in twice, but PostgreSQL stops transactions and the program has to start them again: 3,354 times in 500 rounds.
- Lock and `SERIALIZABLE` only hold when every program that saves a booking uses them. The lock also needs `READ COMMITTED`, the default. The tests show both.
- The two rules in the database ran with `ON CONFLICT DO NOTHING`. With a plain `INSERT` nobody gets in twice either, but the ten people block each other until PostgreSQL stops one: 2,547 ms for a round in place of 6 ms, and 135 of 500 requests ended with a deadlock error (50 rounds).
- Adding the exclusion constraint to a table with 100,000 bookings took 1.9 seconds. The table is locked for that time.
- The time is the middle one of 2,000 bookings by one person, with 100,000 bookings in the table, saving to disk included.

Ten people at exactly the same moment is much harder than a normal day, so 497 against 500 means nothing. A normal day brings fewer doubles, not none. Program and database ran on one GitHub machine, so take the times as a comparison only.

## The same on SurrealDB 4

[SurrealDB](https://surrealdb.com) is a newer database with a query language close to SQL. I asked it the same question: ten connections, 500 rooms, version 4.0.2, with the data in memory and on disk (SurrealKV).

| Way | Two people in one room, of 500: memory | Disk |
|---|---|---|
| Look first, then save | 500 | 500 |
| Both in one statement | 256 | 265 |
| Both in one transaction | 270 | 276 |
| `FOR UPDATE` on the room, then look | 266 | 258 |
| Unique index on the start time | 500 | 500 |
| Write to the room, then look | 0 | 0 |
| Look first, `SERIALIZABLE` | 0 | not offered |
| Unique quarter hours | 0 | 0 |

A SurrealDB transaction works on a picture of the data from the moment it began, so by itself it doesn't see a booking that was saved a little later. The quarter hours are one record for each quarter of an hour, and none of them can exist twice.

**`FOR UPDATE` works differently than in PostgreSQL.** There it locks the room and the next person waits. In SurrealDB nobody waits: [its documentation](https://surrealdb.com/docs/learn/querying/concepts-and-guides/transactions) says that no lock is taken. The database only checks at the end whether somebody has changed the room in the meantime. Here everybody just reads it, so there is no conflict, and two people get in about as often as with the transaction alone.

One write to the room repairs it. If two transactions write to the same record, only the first can finish. Every program that books has to do this:

```sql
BEGIN;
UPDATE room:5 SET asked += 1;
-- look, and save if the hour is free
COMMIT;
```

The one who was slower gets a conflict error, and the program has to start the transaction again. For 500 rooms that happened 4,564 times in memory and 7,122 times on disk. With the quarter hours it was 827 and 984 times.

`BEGIN ISOLATION LEVEL SERIALIZABLE` protects the look itself, with 843 new starts in memory. SurrealKV refuses it with an error. SurrealDS, which I didn't test, offers it according to the documentation.

All numbers are in [results-surreal.json](results-surreal.json), the program is [surreal.py](surreal.py). It ran on GitHub's machines on 25 December 2026. [test_surreal.py](test_surreal.py) holds each save back until both people are in the middle of booking, so it doesn't depend on luck: the first five ways let two people in every time, the others never.

## Run it

You need PostgreSQL 18 or newer and Python 3.11 or newer. **It deletes tables called `bookings`, `rooms` and `quarters`, so give it an empty database.**

```bash
pip install -r requirements.txt
export PGHOST=localhost PGUSER=postgres PGDATABASE=empty
python -m unittest          # each way, with one booking half saved while the next one arrives
python measure.py           # everything above, takes about five minutes
```

The nine ways are in [ways.py](ways.py). The tests run on every change, on both versions.

For SurrealDB you need Python 3.11 or newer and Docker. **It deletes the tables `booking`, `room` and `quarter` in the namespace `test`, database `test`.**

```bash
export SURREAL=localhost:8000 STORE=memory    # or STORE=surrealkv:/tmp/bookings
docker run -d -p 8000:8000 surrealdb/surrealdb:v4.0.2 start --user root --pass root $STORE
python -m unittest test_surreal
python surreal.py                             # seven to nine minutes for each store
```

MIT licence.
