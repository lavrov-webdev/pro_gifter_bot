import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier

from santa.store import GameError, StaleCard, Store


class StoreTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store = Store(Path(temp.name) / 'santa.sqlite3')
        self.code = self.store.create(11, 'Зима', 500, 'А')

    def game(self):
        for uid, name in [(22, 'Б'), (33, 'В'), (44, 'Г')]:
            self.store.join(self.code, uid, name)
        self.store.start(self.code, 11)

    def token(self, giver, receiver):
        self.store.cards(self.code, giver)
        with self.store.connection() as db:
            return db.execute('SELECT token FROM cards WHERE room=? AND giver=? AND receiver=?',
                              (self.code, giver, receiver)).fetchone()[0]

    def parallel(self, moves):
        gate = Barrier(len(moves))
        def play(move):
            gate.wait(timeout=5)
            try:
                return self.store.choose(self.code, *move)
            except StaleCard:
                return 'stale'
        with ThreadPoolExecutor(max_workers=len(moves)) as pool:
            return list(pool.map(play, moves))

    def test_contested_recipient(self):
        self.game()
        moves = [(i, self.token(i, 33)) for i in [11, 22]]
        self.assertCountEqual(self.parallel(moves), ['В', 'stale'])
        self.assertEqual(self.store.room(self.code, 11).drawn, 1)

    def test_simultaneous_short_cycle(self):
        self.game()
        moves = [(11, self.token(11, 22)), (22, self.token(22, 11))]
        results = self.parallel(moves)
        self.assertEqual(results.count('stale'), 1)
        i = results.index('stale')
        self.assertNotIn(moves[i][1], self.store.cards(self.code, moves[i][0]))

    def test_double_click_and_restart(self):
        self.game()
        move = (11, self.token(11, 22))
        self.assertEqual(self.parallel([move, move]), ['Б', 'Б'])
        store = Store(self.store.path)
        self.assertEqual(store.room(self.code, 11).recipient, 'Б')
        self.assertEqual(store.choose(self.code, *move), 'Б')
        with self.assertRaises(GameError):
            store.choose(self.code, 33, move[1])

    def test_join_start_and_identity(self):
        with self.assertRaises(GameError):
            self.store.start(self.code, 11)
        with self.assertRaises(GameError):
            self.store.join(self.code, 22, ' а ')
        self.store.join(self.code, 22, 'Б')
        with self.assertRaises(GameError):
            self.store.start(self.code, 22)
        self.store.start(self.code, 11)
        self.store.join(self.code, 22, 'другое имя')
        with self.assertRaises(GameError):
            self.store.join(self.code, 33, 'В')
        self.assertEqual(len(self.store.mine(11)), 1)
        self.assertEqual(self.store.mine(55), [])
        self.assertEqual(self.store.room(self.code, 22).members[22], 'Б')
