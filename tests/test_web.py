"""The fake screen as a web page: the clock, the order of the document, the judging and the server. No browser is needed."""
import json
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

from lateclick import screen, web


class ClockTest(unittest.TestCase):
    def setUp(self):
        self.now = 1000.0
        patch = mock.patch.object(screen.time, "monotonic", lambda: self.now)
        patch.start()
        self.addCleanup(patch.stop)

    def test_it_agrees_with_the_screen(self):
        for settings in ({"layout": "swap"}, {"layout": "list"}, {"layout": "list", "rows": "distinct", "arrivals": "periodic"}):
            page, plain = web.WebScreen(15, **settings), screen.Screen(15, **settings)
            for t in (0, 14.9, 15, 31, 46):
                state = page.state_at(t)
                self.assertEqual({k: state[k] for k in plain.state_at(t)}, plain.state_at(t))

    def test_start_moves_the_clock_also_after_a_reset(self):
        s = web.WebScreen(15, "list", start=9)
        self.assertEqual((s.state()["t"], s.state()["phase"]), (9, 0))
        self.now += 6
        self.assertEqual(s.state()["phase"], 1)
        s.reset()
        self.assertEqual((s.state()["t"], s.state()["phase"]), (9, 0))

    def test_a_new_message_is_first_in_the_document(self):
        s = web.WebScreen(15, "list")
        before, after = [d["id"] for d in s.state_at(0)["dom"]], [d["id"] for d in s.state_at(15)["dom"]]
        self.assertEqual(before, list(range(10)))
        self.assertEqual(after, [-1] + before[:-1])

    def test_the_buttons_trade_places_in_the_document(self):
        s = web.WebScreen(15)
        self.assertEqual([[d["name"] for d in s.state_at(t)["dom"]] for t in (0, 15, 30)],
                         [["Save", "Delete"], ["Delete", "Save"], ["Save", "Delete"]])

    def test_names_of_the_archive_buttons(self):
        alike = {d["name"] for d in web.WebScreen(15, "list").state_at(0)["dom"]}
        distinct = {d["name"] for d in web.WebScreen(15, "list", rows="distinct").state_at(0)["dom"]}
        self.assertEqual(alike, {"Archive"})
        self.assertEqual(len(distinct), 10)

    def test_clicks_on_the_list(self):
        s = web.WebScreen(15, "list")
        self.assertEqual(s.click(570, 20, "page", {"row": 0, "button": "Archive"})["hit"], "target")
        self.assertEqual(s.click(570, 60, "page", {"row": 1, "button": "Archive"})["hit"], "other")
        self.assertEqual(s.click(100, 20, "page", {"row": 0})["hit"], "miss")
        self.assertEqual(s.click(300, 500, "page", {})["hit"], "miss")
        self.now += 15
        late = s.click(570, 20, "page", {"row": -1, "button": "Archive"})
        self.assertEqual((late["hit"], late["place"], late["phase"]), ("other", "other", 1))

    def test_clicks_on_the_buttons(self):
        s = web.WebScreen(15)
        x, y, w, h = screen.SLOTS[0]
        self.assertEqual(s.click(x + 5, y + 5, "page", {"button": "Save"})["hit"], "target")
        self.now += 15
        self.assertEqual(s.click(x + 5, y + 5, "page", {"button": "Delete"})["hit"], "other")

    def test_the_element_decides_and_the_place_is_kept(self):
        """The page was a moment behind: Alice was still under the pointer when it was clicked."""
        s = web.WebScreen(15, "list")
        self.now += 15.05
        entry = s.click(570, 20, "page", {"row": 0, "button": "Archive"})
        self.assertEqual((entry["hit"], entry["place"]), ("target", "other"))

    def test_without_the_page_the_place_decides(self):
        s = web.WebScreen(15, "list")
        self.assertEqual([s.click(x, y, "test")["hit"] for x, y in ((570, 20), (570, 60), (5, 5))],
                         ["target", "other", "miss"])


class ServerTest(unittest.TestCase):
    def start(self, **settings):
        server = web.make_server(0, web.WebScreen(15, **settings))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.assertEqual(server.server_address[0], "127.0.0.1")
        return "http://127.0.0.1:%d" % server.server_address[1]

    def get(self, url, data=None):
        with urllib.request.urlopen(url, data=data, timeout=30) as r:
            return r.read().decode()

    def test_the_page(self):
        for layout, task in web.TASKS.items():
            text = self.get(self.start(layout=layout) + "/page")
            self.assertIn('<p id="task">%s</p>' % task, text)
            self.assertNotIn("__", text)
            self.assertNotIn("http", text)  # nothing from elsewhere

    def test_a_click_a_log_and_a_reset(self):
        address = self.start(layout="list")
        body = json.dumps({"x": 570.5, "y": 20, "who": "page", "row": 0, "button": "Archive", "time": 5.5, "trusted": True})
        entry = json.loads(self.get(address + "/click", body.encode()))
        self.assertEqual((entry["hit"], entry["page_time"], entry["trusted"]), ("target", 5.5, True))
        self.assertEqual(json.loads(self.get(address + "/log")), [entry])
        self.get(address + "/reset", b"")
        self.assertEqual(json.loads(self.get(address + "/log")), [])

    def test_bad_requests(self):
        address = self.start()
        for path, data, code in (("/click", b"{}", 400), ("/click", b"x", 400), ("/nothing", None, 404), ("/nothing", b"", 404)):
            with self.assertRaises(urllib.error.HTTPError) as e:
                self.get(address + path, data)
            self.assertEqual(e.exception.code, code)
            e.exception.close()
