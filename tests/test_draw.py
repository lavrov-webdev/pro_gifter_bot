import unittest

from santa.draw import candidates


class DrawTest(unittest.TestCase):
    def test_every_order_and_every_choice(self):
        for size in range(2, 6):
            players = set(range(size))

            def explore(choices):
                if len(choices) == size:
                    for start in players:
                        current = start
                        visited = set()
                        while current not in visited:
                            visited.add(current)
                            current = choices[current]
                        self.assertEqual((visited, current), (players, start))
                    return
                for giver in players - choices.keys():
                    allowed = candidates(players, choices, giver)
                    self.assertTrue(allowed)
                    self.assertNotIn(giver, allowed)
                    for receiver in allowed:
                        explore({**choices, giver: receiver})
            explore({})
