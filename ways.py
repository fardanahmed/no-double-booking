"""Nine ways to book a room in PostgreSQL. Some of them let two people into one room."""
from dataclasses import dataclass
from typing import Callable

from psycopg import Connection
from psycopg.errors import SerializationFailure

TABLE = """
CREATE TABLE bookings (
  room int NOT NULL,
  starts timestamptz NOT NULL,
  ends timestamptz NOT NULL,
  CHECK (starts < ends)
)
"""
INDEX = 'CREATE INDEX ON bookings (room, starts)'
TAKEN = 'SELECT 1 FROM bookings WHERE room = %(room)s AND starts < %(ends)s AND ends > %(starts)s'
SAVE = 'INSERT INTO bookings (room, starts, ends) VALUES (%(room)s, %(starts)s, %(ends)s)'


def look_first(db, wish):
    if db.execute(TAKEN, wish).fetchone():
        return False
    db.execute(SAVE, wish)
    return True


def one_statement(db, wish):
    return db.execute(f"""
        INSERT INTO bookings (room, starts, ends)
        SELECT %(room)s, %(starts)s, %(ends)s
        WHERE NOT EXISTS ({TAKEN})
        """, wish).rowcount == 1


def lock_the_room(db, wish):
    db.execute('SELECT 1 FROM rooms WHERE id = %(room)s FOR UPDATE', wish)
    return look_first(db, wish)


def just_save(db, wish):
    return db.execute(f'{SAVE} ON CONFLICT DO NOTHING', wish).rowcount == 1


def save_the_quarters(db, wish):
    free = db.execute("""
        INSERT INTO quarters (room, quarter)
        SELECT %(room)s, generate_series(%(starts)s, %(ends)s - interval '1 minute', interval '15 minutes')
        ON CONFLICT DO NOTHING""", wish).rowcount
    if free < (wish['ends'] - wish['starts']).total_seconds() / 900:
        raise Taken
    db.execute(SAVE, wish)
    return True


class Taken(Exception):
    """Takes back what the transaction has saved so far."""


@dataclass
class Way:
    save: Callable[[Connection, dict], bool]
    rules: tuple[str, ...] = (INDEX,)
    level: str = 'READ COMMITTED'


WAYS = {
    'Look first, then save': Way(look_first),
    'Both in one statement': Way(one_statement),
    'Look first, repeatable read': Way(look_first, level='REPEATABLE READ'),
    'Unique start time': Way(just_save, ('CREATE UNIQUE INDEX ON bookings (room, starts)',)),
    'Lock the room, then look': Way(lock_the_room, (INDEX, 'CREATE TABLE rooms (id int PRIMARY KEY)')),
    'Look first, serializable': Way(look_first, level='SERIALIZABLE'),
    'Unique quarter hours': Way(save_the_quarters, (
        'CREATE TABLE quarters (room int, quarter timestamptz, PRIMARY KEY (room, quarter))',)),
    'Exclusion constraint': Way(just_save, ("""
        ALTER TABLE bookings ADD CONSTRAINT one_at_a_time
        EXCLUDE USING gist (room WITH =, tstzrange(starts, ends) WITH &&)
        """,)),
    'WITHOUT OVERLAPS': Way(just_save, ("""
        ALTER TABLE bookings
        ADD COLUMN during tstzrange GENERATED ALWAYS AS (tstzrange(starts, ends)) STORED,
        ADD CONSTRAINT one_at_a_time UNIQUE (room, during WITHOUT OVERLAPS)
        """,)),
}


def prepare(db, way):
    db.execute('DROP TABLE IF EXISTS bookings, rooms, quarters')
    db.execute('CREATE EXTENSION IF NOT EXISTS btree_gist')
    db.execute(TABLE)
    for rule in way.rules:
        db.execute(rule)


def begin(db, way):
    db.execute(f'SET TRANSACTION ISOLATION LEVEL {way.level}')


def book(db, way, wish, again=lambda: None):
    """One booking in a transaction of its own. True when it got in."""
    while True:
        try:
            with db.transaction():
                begin(db, way)
                return way.save(db, wish)
        except Taken:
            return False
        except SerializationFailure:
            again()  # PostgreSQL asks for this: do the whole transaction once more.


def doubles(db):
    """In how many rooms do two bookings share time?"""
    return db.execute("""
        SELECT count(DISTINCT a.room) FROM bookings a JOIN bookings b
        ON a.room = b.room AND a.ctid < b.ctid AND a.starts < b.ends AND a.ends > b.starts
        """).fetchone()[0]
