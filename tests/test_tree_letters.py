# SPDX-License-Identifier: GPL-3.0-or-later
"""The area tree's names with their own letters (the spec's _spell) and its country names."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'tools', 'addr'))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'tools'))
import icode_remap
import tree_osm

PL = {'code': 'teryt:terc', 'prefix': [2, 4, 7], 'tiers': [
    {'level': 4, 'strip': ['^WOJEWODZTWO '], 'format': 'WOJ. {name}'},
    {'level': 6, 'format': '{name}'},
    {'level': 7, 'strip': ['^(GMINA|MIASTO) ']}], 'twin': {'suffix': ' (GMINA)', 'code_end': '2'},
    'languages': {'5': 'de', '4': 'fr'}, 'translate': ['city'],
    'countries': {7: {616: 'POLSKA', 428: 'ŁOTWA'}}}
UNITS = [(4, '02', 'województwo dolnośląskie'), (6, '0221', 'powiat wałbrzyski'), (6, '0265', 'Wałbrzych'),
         (7, '0221011', 'Boguszów-Gorce'), (7, '0221022', 'gmina Głuszyca'), (7, '0265011', 'Wałbrzych'),
         (6, '0218', 'powiat stargardzki'), (7, '0218011', 'Stargard'), (7, '0218022', 'gmina Stargard')]
PLACES = [('town', 'Boguszów-Gorce', 50.75, 16.2, '0221011'), ('village', 'Łomnica', 50.6, 16.4, '0221022'),
          ('hamlet', 'Kolonia', 50.65, 16.45, '0221022'),
          ('city', 'Wałbrzych', 50.77, 16.28, '0265011', {'de': 'Waldenburg', 'fr': 'Wałbrzych'}),
          ('hamlet', 'Przemocze', 53.3, 15.0, '0218022')]


class SpellTest(unittest.TestCase):
    def test_a_name_keeps_its_own_letters_beside_the_folded_one(self):
        s = tree_osm.build_spec(UNITS, PLACES, PL)
        sp = {tuple(p): d for p, d in s['_spell']}
        self.assertEqual(sp[('WOJ. DOLNOSLASKIE',)], 'WOJ. DOLNOŚLĄSKIE')
        self.assertEqual(sp[('WOJ. DOLNOSLASKIE', 'POWIAT WALBRZYSKI', 'GLUSZYCA')], 'GŁUSZYCA')
        self.assertEqual(sp[('WOJ. DOLNOSLASKIE', 'POWIAT WALBRZYSKI', 'GLUSZYCA', 'LOMNICA')], 'ŁOMNICA')
        self.assertEqual(sp[('WOJ. DOLNOSLASKIE', 'WALBRZYCH', 'WALBRZYCH', 'WALBRZYCH')], 'WAŁBRZYCH')
        self.assertNotIn(('WOJ. DOLNOSLASKIE', 'POWIAT STARGARDZKI', 'STARGARD'), sp)       # nothing to show

    def test_spelled_like(self):
        self.assertEqual(tree_osm.spelled_like('Boguszów-Gorce', 'BOGUSZOW-GORCE'), 'BOGUSZÓW-GORCE')
        self.assertIsNone(tree_osm.spelled_like('Stargard', 'STARGARD'))
        self.assertEqual(tree_osm.spelled_like('gmina Głuszyca', 'GLUSZYCA', PL['tiers'][2]), 'GŁUSZYCA')

    def test_the_country_names_go_into_the_spec(self):
        s = tree_osm.build_spec(UNITS, PLACES, PL)
        self.assertEqual(s['_countries'], {'7': {'616': 'POLSKA', '428': 'ŁOTWA'}})

    def test_the_remap_reads_the_spelling(self):
        import json
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, 'moves.json'), 'w') as f:
                json.dump({'remap': [], 'tree': [[[20, 0], 'LODZ']], 'spell': [[[20, 0], 'ŁÓDŹ']]}, f)
            r = icode_remap.Remap.load(d)
        self.assertEqual(r.spell, {(20, 0): 'ŁÓDŹ'})
        self.assertTrue(r.rebuilt)
        self.assertEqual(icode_remap.Remap().spell, {})


if __name__ == '__main__':
    unittest.main()
