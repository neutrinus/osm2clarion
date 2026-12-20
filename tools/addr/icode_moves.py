#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Give one country's area tree the units it has today: new rows, and rows moved under them.

An area build keeps the base card's area tree, so its units are as the card was made: on the
2011 European card Poland has no gmina Szczawa or Grabowka (2023), WALBRZYCH is a gmina of
POWIAT WALBRZYSKI rather than a city county (2013), and the villages of the abolished gmina
Ostrowice (2019) still sit under it. Every file names a row by its ladder (the row's place
among its siblings at each tier), so nothing already there may move. Here:

- a missing row is appended to the end of its parent's list, so no sibling's place changes;
- a moved row is copied, with everything under it, to the end of its new parent's list. The
  old row stays where it was, as a husk no file we write points at any more.

Every language frame gets the same change (the frames hold the same tree with names in their
own language; the new rows carry the given name in every language) and is written back whole
in the depth-first order the unit needs (icode_tree.py); the frames after one that grew move
down by whole 0x800 sectors.

The moves are given by name in the local-language frame:

    {"to": ["WOJ. MALOPOLSKIE", "POWIAT LIMANOWSKI", "SZCZAWA"],
     "rows": [["WOJ. MALOPOLSKIE", "POWIAT LIMANOWSKI", "KAMIENICA", "SZCZAWA"]]}

creates gmina SZCZAWA (and any missing row above it) and moves the village there. A move with
no rows only creates `to`.

Every file built from the tree afterwards has to follow the moves: moves.json lists each old
ladder with its new one ("remap") and the rows created ("added"). build_addr_country,
build_inter, build_point, build_ev and build_frway read the factory files' ladders through
it (--icode DIR).

    icode_moves.py ICODE001.DAT OUTDIR --iso 616 --moves moves.json [--icadm ICADM021.DAT]
"""
import json
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import icode_io as ic
import icode_tree

VOLUME = 0x800 + 6 * 13
LOCAL = 20          # the local-language frame (POLSKA)


def all_frames(d):
    """[(table entry offset, kind, language, frame byte offset, size in halfwords)] of every frame."""
    a = struct.unpack_from('>I', d, VOLUME)[0]
    p = (a >> 8) * 0x800 + (a & 0xff) * 0x100
    out = []
    while True:
        nxt, sa, tot, _z, _flc, _f20, lang, kind = struct.unpack_from('>HIIIHHBB', d, p)
        out.append((p, kind, lang, (sa >> 8) * 0x800 + (sa & 0xff) * 0x100, tot))
        if nxt == 0xffff:
            return out
        p += 26


def area_frames(d):
    return [(e, lang, base, tot) for e, kind, lang, base, tot in all_frames(d) if kind == 1]


def name_of(r):
    return r.field.split(b'\0')[0].decode('latin-1')


def country_row(d, base, ordinal):
    """The country's row in a frame's top list: ICODE lists every country, ICADM only its own."""
    return next(r for r in ic.read_list(d, base) if r.idx == ordinal)


def row_at(d, base, ordinal, ladder):
    """(row, halfword offset of the list holding it) at a ladder; the list of a country row is 0."""
    row, held = country_row(d, base, ordinal), 0
    for k in ladder[1:]:
        held = row.roff
        row = ic.read_list(d, base + row.roff * 2)[k]
    return row, held


def tail_of(d, off):
    """(the rows' bytes, whether the list carries the deepest-level terminator, back-link) of a list."""
    rows = ic.read_list(d, off)
    p = off + sum(r.rlen * 2 for r in rows)
    deepest = False
    while True:
        rlen, _nlen, _roff, link = struct.unpack_from('>HHII', d, p)
        if not rlen & ic.NOSUB:
            return [bytes(d[r.off:r.off + r.rlen * 2]) for r in rows], deepest, link
        deepest = True
        p += (rlen & 0x7fff) * 2


def plan(d, ordinal, moves):
    """(ops, remap, added, emptied): ops [('new', parent ladder, name) | ('copy', parent ladder, source ladder)]
    in order, remap [(old ladder, new ladder)], added [(ladder, name)], emptied [ladder of a row
    left with nothing under it], resolved in the local frame."""
    frames = area_frames(d)
    _e, _lang, base, _tot = next((f for f in frames if f[1] == LOCAL), frames[0])
    made = {}               # parent ladder: names of rows created under it, in order

    def kids(ladder):
        row, _ = row_at(d, base, ordinal, ladder) if ladder not in made_rows else (None, None)
        have = [name_of(r) for r in ic.children(d, base, row)] if row is not None else []
        return have + made.get(ladder, [])
    made_rows = set()

    def find(names, create, ops, added):
        lad = (ordinal,)
        for nm in names:
            have = kids(lad)
            if nm in have and (lad + (have.index(nm),)) not in moved:
                lad += (have.index(nm),)
            elif create:
                ops.append(('new', lad, nm))
                made.setdefault(lad, []).append(nm)
                lad += (len(have),)
                made_rows.add(lad)
                added.append((lad, nm))
            else:
                raise SystemExit('no row %s (at %s)' % (' / '.join(names), nm))
        return lad
    ops, remap, added, moved = [], [], [], set()
    names = {}
    for m in moves:
        to = find(m['to'], True, ops, added)
        for src_names in m.get('rows', []):
            src = find(src_names, False, ops, added)
            if src in made_rows:
                raise SystemExit('%s is a row created here' % ' / '.join(src_names))
            new = to + (len(kids(to)),)
            ops.append(('copy', to, src))
            made.setdefault(to, []).append(src_names[-1])
            remap.append((src, new))
            names[new] = src_names[-1]
            moved.add(src)
    # a row whose rows all moved away (the abolished gmina Ostrowice) is a husk too
    emptied = sorted({src[:-1] for src in moved
                      if all(src[:-1] + (i,) in moved for i in range(len(kids(src[:-1]))))})
    plan.names = names           # the moved rows' names by new ladder (moves.json "moved")
    return ops, remap, added, emptied


def apply(d, ordinal, nlabels, ops):
    """New bytes with ops applied in every area frame, each frame written back whole in
    depth-first order (icode_tree.py); nlabels is the country's tier count (5 for Poland:
    country, voivodeship, county, gmina, settlement)."""
    def edit(top, _lang):
        for op, parent, x in ops:
            pn, i = icode_tree.at(top, ordinal, parent)
            sub = pn.kids[i][1]
            if sub is None:
                sub = icode_tree.empty_list(len(parent) == nlabels - 1)
                pn.set_sub(i, sub)
            if op == 'new':
                sub.append(ic.pack_row(x.encode('latin-1'), 0, 0, 0, leaf=True))
            else:
                sn, j = icode_tree.at(top, ordinal, x)
                below = sn.kids[j][1]
                sub.append(sn.row_bytes(j), icode_tree.deep_copy(below) if below is not None else None)
    return icode_tree.edit_frames(d, edit)


class Remap:
    """Old ladders to new ones: a ladder under a moved row moves with it."""

    def __init__(self, pairs=(), added=(), emptied=(), moved=(), tree=None):
        self.pairs = sorted(((tuple(a), tuple(b)) for a, b in pairs), key=lambda t: -len(t[0]))
        self.map = dict(self.pairs)
        self.emptied = {tuple(a) for a in emptied}
        self.added = [(tuple(a), n) for a, n in added]
        self.moved = {tuple(a): n for a, n in moved}         # new ladder: name of a moved row
        # a tree written anew (icode_rebuild.py): every row, [ladder, name(, lat, lon)]; no
        # old row survives as a husk, every old ladder is in pairs
        self.tree = [(tuple(r[0]), r[1], tuple(r[2:4]) or None) for r in tree] if tree is not None else None
        self.unmatched = set()       # old rows a rebuilt tree has no row of that name for
        self.own_names = None
        self.spell = {}              # ladder: the name with its own letters (moves.json "spell")
        self.husks = set() if self.rebuilt else {a for a, _ in self.pairs} | self.emptied

    @property
    def rebuilt(self):
        return self.tree is not None

    def __call__(self, ladder):
        lad = tuple(ladder)
        for k in range(len(lad), 0, -1):     # the longest moved prefix
            new = self.map.get(lad[:k])
            if new is not None:
                return new + lad[k:]
        return lad

    def __bool__(self):
        return bool(self.pairs or self.added or self.rebuilt)

    @classmethod
    def load(cls, icode_dir):
        """The remap an icode step left in icode_dir (none where it made no moves)."""
        p = os.path.join(icode_dir or '', 'moves.json')
        if not icode_dir or not os.path.exists(p):
            return cls()
        m = json.load(open(p))
        r = cls(m.get('remap', ()), m.get('added', ()), m.get('emptied', ()), m.get('moved', ()),
                m.get('tree') if m.get('rebuilt') else None)
        r.unmatched = {tuple(a) for a in m.get('unmatched', ())}
        # rows of a rebuilt tree with their own names in other languages, None where the
        # spec gave none (the frames keep the card's)
        r.own_names = {tuple(a): {int(k): v for k, v in t.items()} for a, t in m['own_names']} \
            if 'own_names' in m else None
        r.spell = {tuple(a): d for a, d in m.get('spell', [])}
        return r


def area_icode(icode_dir, card_ic):
    """(ICODE bytes, Remap): the icode step's ICODE001.DAT where it wrote one, else the card's."""
    p = os.path.join(icode_dir or '', 'ICODE001.DAT')
    if icode_dir and os.path.exists(p):
        return open(p, 'rb').read(), Remap.load(icode_dir)
    return card_ic, Remap()


def selftest():
    """Two frames, a voivodeship with two counties: a new gmina gets a village moved from its
    neighbour, and a gmina moves under a new city county."""
    def chain(rows, link, deepest=False):
        return ic.pack_list(rows, link, deepest)
    d = bytearray(0x4000)
    struct.pack_into('>HH', d, ic.ISO_TABLE, 1, 1)
    struct.pack_into('>HH', d, ic.ISO_TABLE + 4, ic.ENTRY, 616)
    frames = []
    sample = [('WOJ. X', [('POWIAT LIMANOWSKI', [('KAMIENICA', [('KAMIENICA', None), ('SZCZAWA', None)])]),
                          ('POWIAT WALBRZYSKI', [('WALBRZYCH', [('WALBRZYCH', None)])])])]
    base = 0x1800
    for lang in (5, 20):
        b = bytearray(0x800)
        end = [0]

        def lay(nodes, link, depth):
            """Write a list and everything under it; (halfword offset, size)."""
            leaf = depth == 4
            rows = [ic.pack_row(n, 0, 0, i, leaf=leaf) for i, (n, _k) in enumerate(nodes)]
            blob = bytearray(chain(rows, link, leaf))
            at = end[0]
            end[0] += len(blob)
            p = 0
            for (_n, sub), r in zip(nodes, rows):
                if sub:
                    so, size = lay(sub, at // 2, depth + 1)
                    struct.pack_into('>IH', blob, p + 4, so, size)
                p += len(r)
            b[at:at + len(blob)] = blob
            return at // 2, len(blob) // 2
        lay([('POLSKA', sample)], 0, 0)
        d[base:base + 0x800] = b
        frames.append((lang, base, end[0] // 2))
        base += -(-end[0] // 0x100) * 0x100       # the next frame right after: no room to grow
    tab = 0x1000 + 0x400
    struct.pack_into('>I', d, VOLUME, ((tab // 0x800) << 8) | ((tab % 0x800) // 0x100))
    for i, (lang, base, tot) in enumerate(frames):
        struct.pack_into('>HIIIHHBB', d, tab + 26 * i, 0xffff if i == len(frames) - 1 else i + 1,
                         ((base // 0x800) << 8) | ((base % 0x800) // 0x100), tot, 0, 0, 0, lang, 1)
    moves = [{'to': ['WOJ. X', 'POWIAT LIMANOWSKI', 'SZCZAWA'],
              'rows': [['WOJ. X', 'POWIAT LIMANOWSKI', 'KAMIENICA', 'SZCZAWA']]},
             {'to': ['WOJ. X', 'WALBRZYCH'], 'rows': [['WOJ. X', 'POWIAT WALBRZYSKI', 'WALBRZYCH']]}]
    ops, remap, added, emptied = plan(bytes(d), 0, moves)
    assert emptied == [(0, 0, 1)], emptied      # POWIAT WALBRZYSKI had only WALBRZYCH
    assert remap == [((0, 0, 0, 0, 1), (0, 0, 0, 1, 0)), ((0, 0, 1, 0), (0, 0, 2, 0))], remap
    assert added == [((0, 0, 0, 1), 'SZCZAWA'), ((0, 0, 2), 'WALBRZYCH')], added
    new = apply(bytes(d), 0, 5, ops)

    def tree(dd, base, row, depth=0):
        return [(name_of(r), r.idx, tree(dd, base, r, depth + 1)) for r in ic.children(dd, base, row)]
    for _e, lang, base, _tot in area_frames(new):
        t = tree(new, base, country_row(new, base, 0))
        assert t == [('WOJ. X', 0, [
            ('POWIAT LIMANOWSKI', 0, [('KAMIENICA', 0, [('KAMIENICA', 0, []), ('SZCZAWA', 1, [])]),
                                      ('SZCZAWA', 1, [('SZCZAWA', 0, [])])]),
            ('POWIAT WALBRZYSKI', 1, [('WALBRZYCH', 0, [('WALBRZYCH', 0, [])])]),
            ('WALBRZYCH', 2, [('WALBRZYCH', 0, [('WALBRZYCH', 0, [])])])])], (lang, t)
        # back-links: each list's last terminator holds the offset of the list its parent is in
        def links(row, held):
            if row.nosub or not row.cnt:
                return
            _r, deepest, link = tail_of(new, base + row.roff * 2)
            assert link == held, (name_of(row), link, held)
            for r in ic.children(new, base, row):
                links(r, row.roff)
        links(country_row(new, base, 0), 0)
        sz = row_at(new, base, 0, (0, 0, 0, 1))[0]
        assert tail_of(new, base + sz.roff * 2)[1]      # the new settlement list carries the deepest terminator
    r = Remap(remap, added, emptied)
    assert r((0, 0, 1, 0, 0)) == (0, 0, 2, 0, 0) and r((0, 0, 0, 0, 0)) == (0, 0, 0, 0, 0) and r((0, 0, 0, 0, 1)) == (0, 0, 0, 1, 0)
    print('icode_moves selftest OK')
    return 0


def main():
    import argparse
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('icode', nargs='?')
    ap.add_argument('outdir', nargs='?')
    ap.add_argument('--iso', type=int)
    ap.add_argument('--moves')
    ap.add_argument('--icadm', help="the country's ICADMnnn.DAT: gets the same moves")
    ap.add_argument('--selftest', action='store_true')
    a = ap.parse_args()
    if a.selftest:
        return selftest()
    d = open(a.icode, 'rb').read()
    ordinal = ic.iso_ordinal(d, a.iso)
    nlabels = len(ic.iso_entry(d, ordinal)[1])
    ops, remap, added, emptied = plan(d, ordinal, json.load(open(a.moves)))
    os.makedirs(a.outdir, exist_ok=True)
    with open(os.path.join(a.outdir, 'ICODE001.DAT'), 'wb') as f:
        f.write(apply(d, ordinal, nlabels, ops))
    if a.icadm:
        with open(os.path.join(a.outdir, os.path.basename(a.icadm)), 'wb') as f:
            f.write(apply(open(a.icadm, 'rb').read(), ordinal, nlabels, ops))
    with open(os.path.join(a.outdir, 'moves.json'), 'w') as f:
        json.dump({'remap': remap, 'added': added, 'emptied': emptied, 'moved': sorted(plan.names.items())}, f)
    for old, new in remap:
        print('%s -> %s' % (old, new))
    for lad, nm in added:
        print('new %s %s' % (lad, nm))
    for lad in emptied:
        print('emptied %s' % (lad,))
    return 0


if __name__ == '__main__':
    sys.exit(main())
