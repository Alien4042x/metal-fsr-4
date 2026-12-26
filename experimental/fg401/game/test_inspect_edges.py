"""Small checks for apparent outlines with and without newly black pixels."""
import unittest
import numpy as np
from inspect_edges import compare


class Edges(unittest.TestCase):
    def setUp(self):
        self.a = np.full((1, 9, 3), 55, dtype=np.uint8)
        self.m = np.full_like(self.a, 98)
        self.b = np.full_like(self.a, 4)
        self.m[0, 4] = 4

    def result(self):
        return compare([self.a, self.m, self.b], point=(4, 0))

    def test_dark_background_with_moving_edge(self):
        report = self.result()
        self.assertEqual(report['samples'][1], [98, 4, 98])
        self.assertEqual((report['dark_centers'], report['matching_current']), (1, 1))
        self.m[0, 4, 2] += 1
        self.assertEqual(self.result()['matching_current'], 0)

    def test_existing_outline(self):
        self.a[:] = self.m
        self.assertEqual(self.result()['dark_centers'], 0)

    def test_one_sided_step(self):
        self.m[0, 0] = 4
        self.assertEqual(self.result()['dark_centers'], 0)

    def test_invalid_point(self):
        with self.assertRaises(ValueError):
            compare([self.a, self.m, self.b], point=(3, 0))


if __name__ == '__main__':
    unittest.main()
