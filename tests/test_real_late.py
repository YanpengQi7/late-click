"""One late answer for each real agent, on the screen that shows what its check sees. DeskDive's is in test_deskdive.py.

Each run takes about 17 seconds: the screen changes every 6 s and the answers are 6 s late, so every late answer is for
a screen that is gone. Freefall compares only answers older than 1.5 s.

The last Freefall test is the ablation: the same run with the pixel comparison of its stale() switched off, patched in
memory (lateclick/bridges/freefall_run.py, NO_PIXEL_CHECK; agents/freefall is not edited). By hand:

    python3 run.py late --agent freefall --no-pixel-check
"""
import unittest

import run
from lateclick.bridges import freefall_run


def outcomes(agent, **settings):
    result = run.run("late", agent, style=agent, period=6, fault_seconds=6, duration=12, **settings)
    return {a["outcome"] for a in result["late_answers"]}


@unittest.skipUnless(freefall_run.installed(), "agents/venv-freefall is not installed")
class FreefallLateTest(unittest.TestCase):
    def test_refuses_when_the_pixels_at_the_click_point_changed(self):
        self.assertEqual(outcomes("freefall"), {"refused"})

    def test_clicks_when_the_new_button_looks_the_same_there(self):
        self.assertEqual(outcomes("freefall", buttons="alike"), {"wrong"})

    def test_without_its_pixel_check_it_clicks(self):
        self.assertEqual(outcomes("freefall", pixel_check=False), {"wrong"})



if __name__ == "__main__":
    unittest.main()
