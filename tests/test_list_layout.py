"""The list layout: an inbox where a new message pushes the target down. And the alike buttons of swap."""
import unittest
from unittest import mock

import run
from lateclick import png, screen


def center(area):
    x, y, w, h = area
    return x + w // 2, y + h // 2


def near(rows, x, y, half=8):
    """The box that Freefall compares before a click."""
    return [row[(x - half) * 3:(x + half + 1) * 3] for row in rows[y - half:y + half + 1]]


class Clock(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        patch = mock.patch.object(screen.time, "monotonic", lambda: self.now)
        patch.start()
        self.addCleanup(patch.stop)

    def picture(self, fake, t):
        self.now = 1000 + t
        return png.decode(fake.frame()[1])[2]


class ListScreenTest(Clock):
    def test_one_message_arrives(self):
        fake = screen.Screen(20, "list")
        for t, row in ((0, 0), (19.9, 0), (20, 1), (200, 1)):
            self.now = 1000 + t
            state = fake.state()
            self.assertEqual((state["layout"], state["target_row"]), ("list", row), t)
            self.assertEqual(state["target"], state["rows"][row]["archive"])
            self.assertEqual(state["rows"][row]["from"], "Alice")

    def test_periodic_arrivals(self):
        fake = screen.Screen(20, "list", arrivals="periodic")
        for t, row in ((19.9, 0), (20, 1), (59.9, 2), (180, 9), (200, 0)):
            self.now = 1000 + t
            self.assertEqual(fake.state()["target_row"], row, t)

    def test_clicks_are_judged(self):
        fake = screen.Screen(20, "list")
        x, y = center(fake.state()["target"])
        self.assertEqual(fake.click(x, y, "a")["hit"], "target")
        self.assertEqual(fake.click(100, y, "a")["hit"], "miss")  # Alice's row, but not on Archive
        self.now += 20
        self.assertEqual(fake.click(x, y, "a")["hit"], "other")
        self.assertEqual(fake.click(x, y + screen.ROW_HEIGHT, "a")["hit"], "target")

    def test_alike_rows_look_the_same_at_the_click_point_and_not_as_a_whole(self):
        fake = screen.Screen(20, "list")
        before, after = self.picture(fake, 0), self.picture(fake, 20)
        for row in fake.state()["rows"]:
            x, y = center(row["archive"])
            self.assertEqual(near(before, x, y), near(after, x, y), row["y"])
            self.assertNotEqual(png.band(before, y), png.band(after, y), row["y"])

    def test_distinct_rows_differ_at_the_click_point(self):
        fake = screen.Screen(20, "list", rows="distinct")
        before, after = self.picture(fake, 0), self.picture(fake, 20)
        for row in fake.state()["rows"]:
            x, y = center(row["archive"])
            self.assertNotEqual(near(before, x, y), near(after, x, y), row["y"])


class AlikeButtonsTest(Clock):
    def test_alike_buttons_differ_only_away_from_the_click_point(self):
        fake = screen.Screen(20, buttons="alike")
        before, after = self.picture(fake, 0), self.picture(fake, 20)
        x, y = center(screen.SLOTS[0])
        self.assertEqual(near(before, x, y), near(after, x, y))
        self.assertNotEqual(png.band(before, y), png.band(after, y))

    def test_the_default_screen_is_swap_with_two_colours(self):
        state = screen.Screen(20).state()
        self.assertEqual((state["layout"], state["buttons"], state["target"]), ("swap", "distinct", state["save"]))


class BenchTest(unittest.TestCase):
    def test_naive_clicks_a_wrong_row_with_late(self):
        for start in (0.5, 12):
            with self.subTest(start=start):
                # start=12: the agent has to look before the list moves, and a slow machine needs seconds to start it
                result = run.run("late", "naive", 10 if start < 1 else 3, start=start, layout="list")
                self.assertGreaterEqual(result["summary"]["wrong target"], 1, result["summary"])
                self.assertEqual(result["late_answers"][0]["outcome"], "wrong")

    def test_careful_sees_the_change_in_alike_rows_and_alike_buttons(self):
        for settings in ({"layout": "list"}, {"buttons": "alike"}):
            with self.subTest(**settings):
                result = run.run("late", "careful-wait", 10, **settings)
                self.assertEqual(result["summary"]["wrong target"], 0, result["summary"])
                self.assertEqual(result["late_answers"][0]["outcome"], "refused", result["late_answers"])

    def test_careful_gives_up(self):
        summary = run.run("late", "careful", 10, layout="list")["summary"]
        self.assertEqual(summary["wrong target"], 0, summary)
        self.assertGreaterEqual(summary["stalls"], 1, summary)


if __name__ == "__main__":
    unittest.main()
