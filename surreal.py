"""The same question for SurrealDB 4: ten people want one room at the same moment. python surreal.py prints one block of results-surreal.json."""
import base64
import json
import os
import sys
import threading
from collections import Counter
from datetime import UTC, datetime, timedelta
from http.client import HTTPConnection

PEOPLE, ROUNDS = 10, 500
DAY = datetime(2027, 3, 30, 10, tzinfo=UTC)

TABLES = """
REMOVE TABLE IF EXISTS booking; REMOVE TABLE IF EXISTS room; REMOVE TABLE IF EXISTS quarter;
DEFINE TABLE booking; DEFINE TABLE room; DEFINE TABLE quarter;
DEFINE INDEX by_room ON booking FIELDS room, starts;
"""
FREE = 'array::is_empty(SELECT VALUE id FROM booking WHERE room = {room} AND starts < {ends} AND ends > {starts})'
SAVE = 'CREATE booking SET room = {room}, starts = {starts}, ends = {ends};'
LOOK_THEN_SAVE = f'LET $free = {FREE}; {{pause}} IF $free {{{{ {SAVE} }}}};'

# {pause} is empty, or a SLEEP in the tests. A tuple is sent in two requests.
WAYS = {
    'Look first, then save': (f'RETURN {FREE};', '{pause} ' + SAVE),
    'Both in one statement': f'{{{{ {LOOK_THEN_SAVE} }}}};',
    'Both in one transaction': f'BEGIN; {LOOK_THEN_SAVE} COMMIT;',
    'FOR UPDATE on the room, then look': f'BEGIN; LET $lock = SELECT * FROM ONLY {{room}} FOR UPDATE; {LOOK_THEN_SAVE} COMMIT;',
    'Unique index on the start time': '{pause} ' + SAVE,
    'Write to the room, then look': f'BEGIN; UPDATE {{room}} SET asked += 1; {LOOK_THEN_SAVE} COMMIT;',
    'Look first, SERIALIZABLE': f'BEGIN ISOLATION LEVEL SERIALIZABLE; {LOOK_THEN_SAVE} COMMIT;',
    'Unique quarter hours': f'BEGIN; INSERT INTO quarter [{{quarters}}]; {{pause}} {SAVE} COMMIT;',
}
RULES = {'Unique index on the start time': 'DEFINE INDEX one_start ON booking FIELDS room, starts UNIQUE;'}


class Taken(Exception):
    """The database says that somebody has the room."""


class Conflict(Exception):
    """Somebody was faster, the transaction has to start again."""


class Database:
    def __init__(self):
        self.line = HTTPConnection(os.environ.get('SURREAL', 'localhost:8000'), timeout=120)
        login = base64.b64encode(b'root:root').decode()
        self.head = {'Accept': 'application/json', 'Authorization': f'Basic {login}', 'Surreal-NS': 'test', 'Surreal-DB': 'test'}

    def run(self, query):
        self.line.request('POST', '/sql', query, self.head)
        answer = self.line.getresponse()
        text = answer.read().decode()
        if answer.status != 200:
            raise RuntimeError(text)
        parts = json.loads(text)
        wrong = ' '.join(str(part['result']) for part in parts if part['status'] != 'OK')
        if 'conflict' in wrong.lower():
            raise Conflict(wrong)
        if 'already' in wrong:
            raise Taken(wrong)
        if wrong:
            raise RuntimeError(wrong)
        return [part['result'] for part in parts]


def wish(room, minutes, pause=''):
    def when(minute):
        return f"d'{(DAY + timedelta(minutes=minute)).isoformat().replace('+00:00', 'Z')}'"
    quarters = ', '.join(f'{{ id: [{room}, {when(minutes + 15 * n)}] }}' for n in range(4))
    return {'room': f'room:{room}', 'starts': when(minutes), 'ends': when(minutes + 60), 'quarters': quarters, 'pause': pause}


def book(db, way, wish, again=lambda: None):
    while True:
        try:
            if isinstance(way, tuple):
                look, save = way
                if db.run(look.format(**wish))[0]:
                    db.run(save.format(**wish))
            else:
                db.run(way.format(**wish))
            return
        except Taken:
            return
        except Conflict:
            again()


def prepare(db, name, rooms):
    db.run(TABLES + RULES.get(name, '') + f'INSERT INTO room [{", ".join(f"{{ id: {n}, asked: 0 }}" for n in range(rooms))}];')


def rush(name, rounds=ROUNDS, people=PEOPLE, pause=''):
    """Every round is a new room. They start at 10:00, 10:15, 10:30 or 10:45, for an hour, so only one can have it."""
    db = Database()
    db.run('DEFINE NAMESPACE IF NOT EXISTS test; USE NS test; DEFINE DATABASE IF NOT EXISTS test;')
    prepare(db, name, rounds)
    ready, again, broken = threading.Barrier(people), [], []

    def person(number):
        try:
            mine = Database()
            for room in range(rounds):
                ready.wait()
                book(mine, WAYS[name], wish(room, 15 * (number % 4), pause), lambda: again.append(1))
        except Exception as error:
            broken.append(error)
            ready.abort()

    crowd = [threading.Thread(target=person, args=[n]) for n in range(people)]
    for one in crowd:
        one.start()
    for one in crowd:
        one.join()
    real = [error for error in broken if not isinstance(error, threading.BrokenBarrierError)]
    if real:
        return {'refused': str(real[0]).split('; it offers')[0]}
    rooms = Counter(db.run('SELECT VALUE room FROM booking;')[0])
    return {'double': sum(n > 1 for n in rooms.values()), 'empty': rounds - len(rooms), 'again': len(again)}


if __name__ == '__main__':
    line = HTTPConnection(os.environ.get('SURREAL', 'localhost:8000'))
    line.request('GET', '/version')
    version = line.getresponse().read().decode().removeprefix('surrealdb-')
    out = {'surrealdb': version, 'store': os.environ.get('STORE', 'unknown'), 'people': PEOPLE, 'rounds': ROUNDS, 'ways': {}}
    for name in WAYS:
        out['ways'][name] = rush(name)
        print(name, out['ways'][name], file=sys.stderr, flush=True)
    print(json.dumps(out, indent=1))
