import unittest

from lateclick import png


class PngTest(unittest.TestCase):
    def rows(self):
        return [bytes((x, y, 7)[i] for x in range(50) for i in range(3)) for y in range(30)]

    def test_round_trip(self):
        rows = self.rows()
        self.assertEqual(png.decode(png.encode(50, 30, rows)), (50, 30, rows))

    def test_box_is_cut_at_the_edges(self):
        rows = self.rows()
        self.assertEqual(png.box(rows, 0, 0, half=2), [rows[0][:6], rows[1][:6]])
        self.assertEqual(png.box(rows, 10, 10, half=1), [rows[9][27:33], rows[10][27:33]])
