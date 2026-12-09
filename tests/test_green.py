# SPDX-License-Identifier: GPL-3.0-or-later
"""green_areas: OSM woods and parks as layer-3 shapes of a background record."""
import os
import pickle
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))
import green_areas

try:
    from shapely.geometry import box, Polygon
    HAVE = True
except ImportError:
    HAVE = False


@unittest.skipUnless(HAVE, 'needs shapely')
class TestShapes(unittest.TestCase):
    def areas(self, items, inside=None):
        with tempfile.NamedTemporaryFile(suffix='.pickle', delete=False) as f:
            pickle.dump(dict(inside=(inside or box(16, 50, 18, 52)).wkb, items=[(k, g.wkb) for k, g in items]), f)
        self.addCleanup(os.unlink, f.name)
        return green_areas.Areas(f.name)

    def test_classify(self):
        self.assertEqual(green_areas.classify({'landuse': 'forest'}), 'forest')
        self.assertEqual(green_areas.classify({'natural': 'wood'}), 'forest')
        self.assertEqual(green_areas.classify({'leisure': 'park'}), 'park')
        self.assertIsNone(green_areas.classify({'landuse': 'meadow'}))
        self.assertIsNone(green_areas.classify({'landuse': 'grass'}))

    def test_parcel_outside_keeps_the_card(self):
        a = self.areas([('forest', box(17.0, 51.0, 17.01, 51.01))])
        self.assertIsNone(a.shapes(1, 15.99, 51.0, 1 / 32, 1 / 48))      # reaches over the boundary
        self.assertEqual(a.shapes(1, 17.5, 51.5, 1 / 32, 1 / 48), [])    # inside, nothing green

    def test_wood_is_clipped_and_typed(self):
        w, h = 1 / 32, 1 / 48
        a = self.areas([('forest', box(17.0 - w, 51.0 - h, 17.0 + w / 2, 51.0 + h / 2)),
                        ('park', box(17.0 + w * 0.7, 51.0 + h * 0.7, 17.0 + w * 0.9, 51.0 + h * 0.9))])
        s1 = a.shapes(1, 17.0, 51.0, w, h)
        self.assertEqual([s['type'] for s in s1], [0xc11a, 0xc11d])
        xs = [x for x, _ in s1[0]['pts']]; ys = [y for _, y in s1[0]['pts']]
        self.assertEqual((min(xs), min(ys)), (0, 0))
        self.assertAlmostEqual(max(xs), 1024, delta=1); self.assertAlmostEqual(max(ys), 1024, delta=1)
        self.assertEqual(s1[0]['pts'][0], s1[0]['pts'][-1])
        s2 = a.shapes(2, 17.0, 51.0, 1 / 8, 1 / 12)
        self.assertEqual([s['type'] for s in s2], [0x501a, 0x501d][:len(s2)])

    def test_overlap_is_drawn_once(self):
        w, h = 1 / 32, 1 / 48
        a = self.areas([('forest', box(17.0, 51.0, 17.0 + w / 2, 51.0 + h / 2)),
                        ('park', box(17.0, 51.0, 17.0 + w / 2, 51.0 + h / 2))])
        self.assertEqual([s['type'] for s in a.shapes(1, 17.0, 51.0, w, h)], [0xc11a])

    def test_small_patch_and_small_clearing(self):
        w, h = 1 / 32, 1 / 48
        tiny = box(17.001, 51.001, 17.0012, 51.0012)                      # 4e-8 deg2
        wood = Polygon(box(17.005, 51.005, 17.02, 51.015).exterior,
                       [box(17.010, 51.010, 17.0105, 51.0105).exterior])  # clearing 2.5e-7 deg2
        s = self.areas([('forest', tiny), ('forest', wood)]).shapes(1, 17.0, 51.0, w, h)
        self.assertEqual(len(s), 1)


@unittest.skipUnless(HAVE, 'needs shapely')
class TestRecord(unittest.TestCase):
    def test_layer_swap_keeps_the_other_layers(self):
        import bg_encode, clarion_bg
        sea = [dict(type=0xc012, ref=0xffff, pts=[(0, 0), (0, 100), (100, 100), (100, 0), (0, 0)])]
        old = [dict(type=0xc11a, ref=0xffff, pts=[(5, 5), (5, 50), (50, 50), (50, 5), (5, 5)])]
        plain, _ = bg_encode.build_parcel_record(1, 76, 941, 3, 4, sea, [], [], extra_layers={3: old})
        rec = clarion_bg.parse_record(plain)
        self.assertEqual(clarion_bg.build_record(rec), plain)
        new = [dict(type=0xc11d, ref=0xffff, pts=[(7, 7), (7, 70), (70, 70), (70, 7), (7, 7)])]
        rec['layers'][green_areas.LAYER] = dict(kind=0x80, shapes=new)
        back = clarion_bg.parse_record(clarion_bg.build_record(rec))
        self.assertEqual(back['layers'][3]['shapes'][0]['type'], 0xc11d)
        self.assertEqual(back['layers'][3]['shapes'][0]['pts'], new[0]['pts'])
        self.assertEqual(back['layers'][1]['shapes'][0]['pts'], sea[0]['pts'])


if __name__ == '__main__':
    unittest.main()
