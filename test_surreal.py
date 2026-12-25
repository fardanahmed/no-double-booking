"""Two people, one half an answer ahead: each looks, waits 300 ms and saves. So the second always looks before the first has saved."""
import os
import unittest

from surreal import WAYS, rush

ROUNDS = 3
LETS_TWO_IN = {
    'Look first, then save', 'Both in one statement', 'Both in one transaction',
    'FOR UPDATE on the room, then look', 'Unique index on the start time',
}


@unittest.skipUnless('SURREAL' in os.environ, 'needs a SurrealDB 4 with an empty database, SURREAL=localhost:8000')
class SurrealTest(unittest.TestCase):
    def test_each_way(self):
        for name in WAYS:
            with self.subTest(name):
                result = rush(name, ROUNDS, people=2, pause='SLEEP 300ms;')
                if 'refused' in result:
                    self.assertEqual(name, 'Look first, SERIALIZABLE', result)
                    self.assertNotEqual(os.environ.get('STORE'), 'memory', result)
                    continue
                self.assertEqual(result['double'], ROUNDS if name in LETS_TWO_IN else 0, result)
                self.assertEqual(result['empty'], 0, result)


if __name__ == '__main__':
    unittest.main()
