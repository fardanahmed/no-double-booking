# No double booking

Ten people want the same room at the same moment. I tried nine ways to let only one of them in, on PostgreSQL 18 and 19, 500 times each. Four of the nine let two people into one room.

| Way | Two people in one room, of 500 | One booking, alone |
|---|---|---|
| Look first, then save | 497 | 0.83 ms |
| Both in one statement (`WHERE NOT EXISTS`) | 496 | 0.64 ms |
| Look first, `REPEATABLE READ` | 500 | 0.83 ms |
| Unique index on the start time | 500 | 0.63 ms |
| Lock the room, then look | 0 | 1.00 ms |
| Look first, `SERIALIZABLE` | 0 | 0.84 ms |
| Unique quarter hours | 0 | 0.84 ms |
| Exclusion constraint | 0 | 0.69 ms |
| `WITHOUT OVERLAPS`, since PostgreSQL 18 | 0 | 0.69 ms |

The numbers are from PostgreSQL 19. Those from 18 are in [results.json](results.json) and say the same.

**I would take the exclusion constraint.** It is one rule in the database, it can leave out cancelled bookings, and no program can forget it.

```sql
CREATE EXTENSION IF NOT EXISTS btree_gist;

ALTER TABLE bookings ADD CONSTRAINT one_at_a_time
EXCLUDE USING gist (room WITH =, tstzrange(starts, ends) WITH &&);
```

## What was measured

- Ten connections, 500 rooms, one round for each room. In every round the ten ask for one hour that starts at 10:00, 10:15, 10:30 or 10:45. Each of these overlaps all the others, so one booking is right.
- `SERIALIZABLE` lets nobody in twice, but PostgreSQL stops transactions and the program has to start them again: 4,017 times in 500 rounds.
- The time is the middle one of 2,000 bookings by one person, with 100,000 bookings in the table, saving to disk included.

Ten people at exactly the same moment is much harder than a normal day. A normal day brings fewer doubles, not none. Program and database ran on one GitHub machine, so take the times as a comparison only.

## Run it

You need PostgreSQL 18 or newer and Python 3.11 or newer. **It deletes tables called `bookings`, `rooms` and `quarters`, so give it an empty database.**

```bash
pip install -r requirements.txt
export PGHOST=localhost PGUSER=postgres PGDATABASE=empty
python -m unittest          # each way, with one booking half saved while the next one arrives
python measure.py           # the table above, takes about a minute
```

The nine ways are in [ways.py](ways.py). The tests run on every change, on both versions.

MIT licence.
