"""python -m unittest: the plain cases, and one booking that is half saved while the next one arrives."""
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import psycopg
from psycopg.errors import ExclusionViolation, SerializationFailure

from ways import SAVE, WAYS, begin, book, doubles, prepare

LETS_TWO_IN = {'Look first, then save', 'Both in one statement', 'Look first, repeatable read', 'Unique start time'}


def wish(minutes, room=1):
    starts = datetime(2027, 3, 30, 10, tzinfo=UTC) + timedelta(minutes=minutes)
    return {'room': room, 'starts': starts, 'ends': starts + timedelta(hours=1)}


class Ways(unittest.TestCase):
    def setUp(self):
        self.one, self.two, self.watch = (psycopg.connect(autocommit=True) for _ in range(3))
        for db in (self.one, self.two, self.watch):
            self.addCleanup(db.close)

    def ready(self, way):
        prepare(self.watch, way)
        if 'rooms' in ' '.join(way.rules):
            self.watch.execute('INSERT INTO rooms VALUES (1), (2)')

    def test_one_after_the_other(self):
        for name, way in WAYS.items():
            with self.subTest(name):
                self.ready(way)
                self.assertTrue(book(self.one, way, wish(0)))
                self.assertFalse(book(self.two, way, wish(0)), 'the same time')
                self.assertEqual(book(self.two, way, wish(15)), name == 'Unique start time', 'a time that overlaps')
                self.assertTrue(book(self.two, way, wish(75)), 'after it')
                self.assertTrue(book(self.two, way, wish(-60)), 'ends when the first one starts')
                self.assertTrue(book(self.two, way, wish(0, room=2)), 'another room')

    def half_saved(self, first, second):
        """The second person books while the first one is not finished. In how many rooms are two people now?"""
        self.ready(first)
        with ThreadPoolExecutor() as pool:
            try:
                with self.one.transaction():
                    begin(self.one, first)
                    self.assertTrue(first.save(self.one, wish(0)))
                    other = pool.submit(book, self.two, second, wish(15))
                    while not (other.done() or self.watch.execute('SELECT 1 FROM pg_locks WHERE NOT granted').fetchone()):
                        pass
            except SerializationFailure:
                pass  # The second one was faster, and the first has to start again.
            other.result()
        return doubles(self.watch)

    def test_the_second_arrives_while_the_first_is_half_saved(self):
        for name, way in WAYS.items():
            with self.subTest(name):
                self.assertEqual(self.half_saved(way, way), name in LETS_TWO_IN)

    def test_the_lock_needs_read_committed(self):
        lock = replace(WAYS['Lock the room, then look'], level='REPEATABLE READ')
        self.assertEqual(self.half_saved(lock, lock), 1)

    def test_one_program_that_does_not_take_part(self):
        look = WAYS['Look first, then save']
        for name in 'Lock the room, then look', 'Look first, serializable':
            with self.subTest(name):
                self.assertEqual(self.half_saved(WAYS[name], look), 1)

    def test_the_rule_stops_a_plain_insert_too(self):
        self.ready(WAYS['Exclusion constraint'])
        self.one.execute(SAVE, wish(0))
        with self.assertRaises(ExclusionViolation) as refused:
            self.two.execute(SAVE, wish(15))
        self.assertEqual(refused.exception.sqlstate, '23P01')


if __name__ == '__main__':
    unittest.main()
