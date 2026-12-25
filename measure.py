"""Ten people want one room at the same moment, 500 times for each way: python measure.py > results.json"""
import json
import statistics
import sys
import threading
import time
from datetime import UTC, datetime, timedelta

import psycopg
from psycopg.errors import DeadlockDetected, ExclusionViolation

from ways import SAVE, WAYS, book, doubles, prepare

PEOPLE, ROUNDS, OLD, ALONE = 10, 500, 100_000, 2_000
DAY = datetime(2027, 3, 30, 10, tzinfo=UTC)


def wish(room, starts):
    return {'room': room, 'starts': starts, 'ends': starts + timedelta(hours=1)}


def rush(db, way, rounds=ROUNDS, book=book):
    """Every round is a new room. The ten start at 10:00, 10:15, 10:30 or 10:45, for an hour, so only one can have it."""
    prepare(db, way)
    if 'rooms' in ' '.join(way.rules):
        db.execute('INSERT INTO rooms SELECT generate_series(0, %s)', [rounds])
    ready = threading.Barrier(PEOPLE)
    again, broken = [], []

    def person(number):
        try:
            with psycopg.connect(autocommit=True) as mine:
                for room in range(rounds):
                    ready.wait()
                    book(mine, way, wish(room, DAY + timedelta(minutes=15 * (number % 4))), lambda: again.append(1))
        except Exception as error:
            broken.append(error)
            ready.abort()

    start = time.perf_counter()
    people = [threading.Thread(target=person, args=[n]) for n in range(PEOPLE)]
    for one in people:
        one.start()
    for one in people:
        one.join()
    took = time.perf_counter() - start
    if broken:
        raise broken[0]
    rooms = db.execute('SELECT count(DISTINCT room) FROM bookings').fetchone()[0]
    return {'double': doubles(db), 'empty': rounds - rooms, 'again': len(again), 'round_ms': round(took / rounds * 1000, 1)}


def plain(db, way, wish, deadlock):
    """The same rule with an INSERT that has no ON CONFLICT."""
    try:
        db.execute(SAVE, wish)
    except ExclusionViolation:
        pass
    except DeadlockDetected:
        deadlock()


def fill(db):
    old = "SELECT n %% 1000, %(day)s::timestamptz + n / 1000 * interval '1 day' FROM generate_series(0, %(old)s - 1) n"
    db.execute(f"INSERT INTO bookings (room, starts, ends) SELECT room, starts, starts + interval '1 hour' FROM ({old}) x (room, starts)", {'day': DAY, 'old': OLD})


def adding(db, way):
    """Milliseconds to add the rule to a table with 100,000 bookings. Nobody can book in that time."""
    prepare(db, way)
    db.execute('ALTER TABLE bookings DROP CONSTRAINT one_at_a_time')
    fill(db)
    start = time.perf_counter()
    for rule in way.rules:
        db.execute(rule)
    return round((time.perf_counter() - start) * 1000)


def alone(db, way):
    """One person, nobody else around, 100,000 bookings in the table. Milliseconds for one booking."""
    prepare(db, way)
    if 'rooms' in ' '.join(way.rules):
        db.execute('INSERT INTO rooms SELECT generate_series(0, 999)')
    fill(db)
    if 'quarters' in ' '.join(way.rules):
        db.execute("INSERT INTO quarters SELECT room, generate_series(starts, ends - interval '1 minute', interval '15 minutes') FROM bookings")
    db.execute('VACUUM ANALYZE')
    took = []
    for n in range(ALONE):
        new = wish(n % 1000, DAY + timedelta(days=n // 1000 * 7, hours=3))
        start = time.perf_counter()
        assert book(db, way, new)
        took.append((time.perf_counter() - start) * 1000)
    return round(statistics.median(took), 2)


if __name__ == '__main__':
    with psycopg.connect(autocommit=True) as db:
        out = {'postgresql': db.execute('SHOW server_version').fetchone()[0], 'people': PEOPLE, 'rounds': ROUNDS, 'ways': {}}
        for name, way in WAYS.items():
            out['ways'][name] = {**rush(db, way), 'alone_ms': alone(db, way)}
            print(name, out['ways'][name], file=sys.stderr, flush=True)
        rule = WAYS['Exclusion constraint']
        out['plain insert, 50 rounds'] = rush(db, rule, 50, plain)
        out['adding the rule, ms'] = adding(db, rule)
    print(json.dumps(out, indent=1))
