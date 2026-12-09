#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Woods and parks of a map tile's background, redrawn from OSM (area mode).

An area build keeps the base card's background, so its woods and parks are as old as the card.
This swaps one layer of the level-1 and level-2 background records, the green areas (layer 3:
class 01a wood, 01b heath, 01d park), for OSM's, in every parcel that lies wholly inside the
area's boundary. Water, built-up land, railways, borders, labels and icons stay the card's.
A parcel that reaches over the boundary, or whose record does not rebuild byte for byte, keeps
the card's layer.

    green_areas.py extract PBF OUT.pickle --relation ID[,ID] [--bbox lon0,lat0,lon1,lat1]
    green_areas.py apply --profile NAME AREAS.pickle TILE_IN TILE_OUT [TILE_IN TILE_OUT ...]

extract reads landuse=forest and natural=wood (wood), natural=heath (heath) and leisure=park,
garden, golf_course and nature-free landuse=village_green, cemetery (park). Meadows and grass
are left out: the card draws none, and in farmland they would paint whole parcels green.
Needs osmium and shapely.
"""
import os
import pickle
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

RULES = [('landuse', {'forest'}, 'forest'), ('natural', {'wood'}, 'forest'), ('natural', {'heath'}, 'heath'),
         ('leisure', {'park', 'garden', 'golf_course'}, 'park'), ('landuse', {'village_green', 'cemetery'}, 'park')]
CLASS = {'forest': 0x01a, 'heath': 0x01b, 'park': 0x01d}
LAYER = 3
NLAYERS = 26                           # the layer table of every shipped record that has one
PREFIX = {1: 0xc100, 2: 0x5000}        # the shape type's high bits, read off the 2011 card's layer 3
MIN_AREA = {1: 5e-7, 2: 2e-5}          # smallest patch drawn per level, in square degrees
MIN_HOLE = {1: 2e-6, 2: 8e-5}          # a clearing smaller than this is filled
SIMPLIFY = 1.5e-5                      # extract: about one level-1 parcel unit
MAX_PLAIN = 120000                     # a record larger than this is thinned out (shipped ones stay far below)


def classify(tags):
    for key, values, kind in RULES:
        if tags.get(key) in values:
            return kind
    return None


def extract(argv):
    import osmium
    from shapely import wkb
    from shapely.geometry import box
    from shapely.ops import unary_union
    rel, clip = set(), None
    if '--relation' in argv:
        i = argv.index('--relation'); rel = {int(v) for v in argv[i + 1].split(',')}; del argv[i:i + 2]
    if '--bbox' in argv:
        i = argv.index('--bbox'); clip = box(*(float(v) for v in argv[i + 1].split(','))); del argv[i:i + 2]
    src, dest = argv
    if not rel:
        raise SystemExit('extract wants --relation ID: the boundary the areas are redrawn inside')
    fab = osmium.geom.WKBFactory()
    items, inside, count = [], [], {}

    class H(osmium.SimpleHandler):
        def area(self, a):
            if not a.from_way() and a.orig_id() in rel:
                try:
                    inside.append(wkb.loads(fab.create_multipolygon(a), hex=True))
                except (RuntimeError, osmium.InvalidLocationError) as e:
                    raise SystemExit('relation %d does not close: %s' % (a.orig_id(), e))
            kind = classify({t.k: t.v for t in a.tags})
            if kind is None:
                return
            try:
                g = wkb.loads(fab.create_multipolygon(a), hex=True)
            except (RuntimeError, osmium.InvalidLocationError):
                return
            if clip is not None:
                if not g.intersects(clip):
                    return
            g = g.simplify(SIMPLIFY)
            if g.is_empty or g.area < MIN_AREA[1]:
                return
            items.append((kind, g.wkb))
            count[kind] = count.get(kind, 0) + 1

    H().apply_file(src, locations=True, idx='flex_mem')
    if not inside:
        raise SystemExit('no relation %s in %s' % (sorted(rel), src))
    edge = unary_union(inside)
    if clip is not None:
        edge = edge.intersection(clip)
    with open(dest, 'wb') as f:
        pickle.dump(dict(inside=edge.wkb, items=items), f)
    print('green areas', len(items), dict(sorted(count.items())), 'inside %.2f deg2' % edge.area)


class Areas:
    def __init__(self, path):
        from shapely import wkb
        from shapely.prepared import prep
        from shapely.strtree import STRtree
        with open(path, 'rb') as f:
            d = pickle.load(f)
        self.inside = prep(wkb.loads(d['inside']))
        self.kinds = [k for k, _ in d['items']]
        self.polys = [wkb.loads(b) for _, b in d['items']]
        self.tree = STRtree(self.polys)

    def shapes(self, level, lon0, lat0, w, h, scale=1.0):
        """The layer's shapes for one parcel, or None when the parcel is not wholly inside."""
        import bg_encode
        from shapely.geometry import box, Polygon
        from shapely.ops import unary_union
        rect = box(lon0, lat0, lon0 + w, lat0 + h)
        if not self.inside.contains(rect):
            return None
        by = {}
        for i in self.tree.query(rect):
            p = self.polys[int(i)]
            if p.intersects(rect):
                by.setdefault(self.kinds[int(i)], []).append(p)
        out, taken = [], None
        for kind in ('forest', 'park', 'heath'):      # an overlap is drawn once, as the first kind
            if kind not in by:
                continue
            g = unary_union([p if p.is_valid else p.buffer(0) for p in by[kind]]).intersection(rect)
            if taken is not None:
                g = g.difference(taken)
            taken = g if taken is None else taken.union(g)
            for p in (g.geoms if hasattr(g, 'geoms') else [g]):
                if p.geom_type != 'Polygon' or p.area < MIN_AREA[level] * scale:
                    continue
                p = Polygon(p.exterior, [r for r in p.interiors if Polygon(r).area >= MIN_HOLE[level] * scale])
                for q in bg_encode.no_holes(p):
                    if q.geom_type != 'Polygon' or q.is_empty:
                        continue
                    s = bg_encode.ring_shape(q.exterior, lon0, lat0, w, h, PREFIX[level] | CLASS[kind])
                    if s:
                        out.append(s)
        out.sort(key=lambda s: (s['type'], s['pts']))
        return out


def apply_tile(areas, src, dest, fmt):
    import clarion_bg
    import clarion_tile
    with open(src, 'rb') as f:
        d = f.read()
    t = clarion_tile.read_tile(d)
    st = dict(records=0, redrawn=0, outside=0, kept_odd=0, thinned=0, shapes_in=0, shapes_out=0)
    for L in t['sections'][0]['levels']:
        level = L['level']
        if level not in PREFIX:
            continue
        for D in L['dirs']:
            for row, s in D['slots'].items():
                per = 4 if s.get('ext') else 2
                body = bytearray(s['body'])
                for r in s['recs']:
                    if r.get('sub') or r['k'] % per != per - 1 or not fmt.is_zlib(r['raw']):
                        continue
                    plain = fmt.inflate(r['raw'])
                    if struct.unpack_from('>H', plain, 4)[0] not in (0x19, 0xfa):   # 0xfa on an X08-02 card
                        continue
                    st['records'] += 1
                    lon0, lat0, w, h = clarion_bg.parcel_geo(level, D['y'], (D['x'] + fmt.x_base) & 0xffff,
                                                             row, r['k'] // per)
                    shapes = areas.shapes(level, lon0, lat0, w, h)
                    if shapes is None:
                        st['outside'] += 1
                        continue
                    try:
                        rec = clarion_bg.parse_record(plain)
                        whole = clarion_bg.build_record(rec) == plain
                    except AssertionError:
                        whole = False
                    old = rec['layers'].get(LAYER) if whole else None
                    if not whole or (old is not None and ('raw' in old or old.get('more') or old['kind'] != 0x80)) \
                            or 0 < rec['nlayers'] <= LAYER:
                        st['kept_odd'] += 1
                        continue
                    if not rec['nlayers'] and shapes:
                        rec['nlayers'] = NLAYERS     # a parcel of bare land: the record had no layer table
                    st['shapes_in'] += len(old['shapes']) if old else 0
                    scale = 1.0
                    while True:
                        if shapes:
                            rec['layers'][LAYER] = dict(kind=0x80, shapes=shapes)
                        else:
                            rec['layers'].pop(LAYER, None)
                        new = clarion_bg.build_record(rec)
                        if len(new) <= MAX_PLAIN:
                            break
                        scale *= 2; st['thinned'] += 1
                        shapes = areas.shapes(level, lon0, lat0, w, h, scale)
                    st['shapes_out'] += len(shapes)
                    st['redrawn'] += 1
                    if new == plain:
                        continue
                    r['raw'] = fmt.deflate(new); r['words'] = len(new) // 2
                    struct.pack_into('>II', body, 8 * r['k'], len(r['raw']) // 2, r['words'])
                s['body'] = bytes(body)
    b = clarion_tile.write_tile(t)
    with open(dest, 'wb') as f:
        f.write(b)
    return st, len(d), len(b)


def main(argv):
    if argv[:1] == ['extract']:
        return extract(argv[1:])
    if argv[:1] != ['apply']:
        sys.exit(__doc__)
    import clarion_profile
    argv = argv[1:]
    P = clarion_profile.take_arg(argv)
    if len(argv) < 3 or len(argv) % 2 != 1:
        sys.exit(__doc__)
    areas = Areas(argv[0])
    for src, dest in zip(argv[1::2], argv[2::2]):
        st, n0, n1 = apply_tile(areas, src, dest, P.fmt)
        print('%s: %s, %d -> %d bytes' % (os.path.basename(src), ', '.join('%s %d' % kv for kv in st.items()), n0, n1))


if __name__ == '__main__':
    import cli_help; cli_help.help_exit(__doc__)
    main(sys.argv[1:])
