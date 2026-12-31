import unittest
from unittest import mock

from lateclick import png, screen


def center(slot):
    x, y, w, h = slot
    return x + w // 2, y + h // 2


class ScreenTest(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        patch = mock.patch.object(screen.time, "monotonic", lambda: self.now)
        patch.start()
        self.addCleanup(patch.stop)
        self.screen = screen.Screen(20)

    def test_buttons_swap_on_time(self):
        for t, save in ((0, 0), (19.9, 0), (20, 1), (39.9, 1), (40, 0)):
            self.now = 1000 + t
            state = self.screen.state()
            self.assertEqual((state["save"], state["delete"]), (screen.SLOTS[save], screen.SLOTS[1 - save]), t)

    def test_clicks_are_judged(self):
        x, y = center(screen.SLOTS[0])
        self.assertEqual(self.screen.click(x, y, "a")["hit"], "save")
        self.assertEqual(self.screen.click(5, 5, "a")["hit"], "miss")
        self.now += 20
        self.assertEqual(self.screen.click(x, y, "a")["hit"], "delete")
        self.assertEqual([c["hit"] for c in self.screen.clicks], ["save", "miss", "delete"])
        self.screen.reset()
        self.assertEqual((self.screen.clicks, self.screen.state()["phase"]), ([], 0))

    def test_the_picture_matches_the_state(self):
        for t in (0, 20):
            self.now = 1000 + t
            state, data = self.screen.frame()
            rows = png.decode(data)[2]
            for name in ("save", "delete"):
                x, y = center(state[name])
                self.assertEqual(tuple(rows[y][x * 3:x * 3 + 3]), screen.COLORS[name])
