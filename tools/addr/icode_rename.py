#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Rename rows of one country's area tree in ICODE001.DAT, as OSM names them today.

An area build keeps the base card's area tree (voivodeship, county, municipality,
settlement), so its names are as old as the card: on the 2011 European card Poland still
has CZYZEW-OSADA, STARGARD SZCZECINSKI and POWIAT JELENIOGORSKI. Every file that names a
row does it by index, so a rename keeps the tree's shape and nothing else moves:

- a name that fits the row's name field is written into it, NUL-padded;
- a longer one rewrites the row's whole chain (its siblings) at the end of the language's
  frame, in the slack before the next frame: the parent row's offset and size move with it,
  and the chains under it get their back-link to it. The frame's size in the volume table
  grows; nothing else in the file changes.

A rule is {"old": NAME, "new": NAME} with optional "tier" (1 = the country's first tier
under it, e.g. a voivodeship) and "parent" (the name of the row above). Every language
frame is searched, so a name the frame spells in its own language (BRESLAU) is left alone.

    icode_rename.py ICODE001.DAT OUT.DAT --iso 616 --rules renames.json
    icode_rename.py CARD.img OUTDIR --iso 616 --rules renames.json    # as the card stores it, plus card.json
"""
import json
import os
import struct
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import icode_io as ic

VOLUME = 0x800 + 6 * 13          # the slot that points at the area frames' table


def frame_table(d):
    """[(table entry offset, language, frame byte offset, size in halfwords)]."""
    a = struct.unpack_from('>I', d, VOLUME)[0]
    p = (a >> 8) * 0x800 + (a & 0xff) * 0x100
    out = []
    while True:
        nxt, sa, tot, _z, _flc, _f20, lang, kind = struct.unpack_from('>HIIIHHBB', d, p)
        if kind == 1:
            out.append((p, lang, (sa >> 8) * 0x800 + (sa & 0xff) * 0x100, tot))
        if nxt == 0xffff:
            return out
        p += 26


def name_of(r):
    return r.field.split(b'\0')[0].decode('utf-8', 'replace')


def chain_end(d, off):
    """Byte offset just past a chain's last terminator (the one carrying the back-link)."""
    rows = ic.read_list(d, off)
    p = off + sum(r.rlen * 2 for r in rows)
    while True:
        rlen, nlen = struct.unpack_from('>HH', d, p)
        p += (rlen & 0x7fff) * 2
        if not rlen & ic.NOSUB:
            return p


def matches(rule, name, tier, parent):
    return (rule['old'] == name and rule.get('tier', tier) == tier
            and rule.get('parent', parent) == parent)


def rename(d, iso, rules):
    """(new bytes, [(language, tier, old, new, how)]) with rules applied in every frame."""
    d = bytearray(d)
    done = []
    order = ic.iso_ordinal(d, iso)
    frames = frame_table(d)
    for k, (entry, lang, base, tot) in enumerate(frames):
        limit = frames[k + 1][2] if k + 1 < len(frames) else len(d)
        top = ic.read_list(d, base)
        country = top[order]
        grow = []            # (parent row offset, chain offset, {row index: new name})

        def walk(row, tier, parent_name):
            if row.nosub or not row.cnt:
                return
            off = base + row.roff * 2
            kids = ic.read_list(d, off)
            longer = {}
            for i, r in enumerate(kids):
                nm = name_of(r)
                rule = next((x for x in rules if matches(x, nm, tier, parent_name)), None)
                if rule:
                    new = rule['new'].encode('utf-8')
                    if len(new) <= r.nlen * 2:
                        d[r.off + 12:r.off + 12 + r.nlen * 2] = new + bytes(r.nlen * 2 - len(new))
                        done.append((lang, tier, nm, rule['new'], 'in place'))
                    else:
                        longer[i] = rule['new']
                walk(r, tier + 1, nm)
            if longer:
                grow.append((row.off, off, longer))

        walk(country, 1, name_of(country))
        end = base + tot * 2
        for prow, off, longer in grow:
            kids = ic.read_list(d, off)
            tail = bytes(d[off + sum(r.rlen * 2 for r in kids):chain_end(d, off)])
            new_roff = (end - base) // 2
            body = b''
            for i, r in enumerate(kids):
                if i in longer:
                    nm = longer[i].encode('utf-8')
                    nm += b'\0' * (-len(nm) % 2)
                    body += struct.pack('>HHIHH', (len(nm) // 2 + 6) | (ic.NOSUB if r.nosub else 0), len(nm) // 2,
                                        r.roff, r.cnt, r.idx) + nm
                    done.append((lang, None, name_of(r), longer[i], 'chain moved'))
                else:
                    body += bytes(d[r.off:r.off + r.rlen * 2])
            chain = body + tail
            if end + len(chain) > limit:
                raise SystemExit('language %d: no room after the frame for a moved chain (%d bytes)' % (lang, len(chain)))
            d[end:end + len(chain)] = chain
            struct.pack_into('>IH', d, prow + 4, new_roff, len(chain) // 2)
            for r in kids:           # the chains under it link back to it
                if not r.nosub and r.cnt:
                    p = chain_end(d, base + r.roff * 2) - 12
                    assert struct.unpack_from('>HHI', d, p) == (ic.TERM, 0, 0xffffffff), 'odd back-link'
                    struct.pack_into('>I', d, p + 8, new_roff)
            end += len(chain)
        if end != base + tot * 2:
            struct.pack_into('>I', d, entry + 6, (end - base) // 2)
    return bytes(d), done


def selftest():
    """A two-frame file with one country, two tiers: rename in place and with a move."""
    def chain(rows, parent, deepest=False):
        return ic.pack_list(rows, parent, deepest)
    d = bytearray(0x8000)
    struct.pack_into('>HH', d, ic.ISO_TABLE, 1, 1)
    struct.pack_into('>HH', d, ic.ISO_TABLE + 4, ic.ENTRY, 616)
    frames = []
    for lang, base in ((2, 0x2000), (7, 0x5000)):
        # top chain at 0, the country's tier-1 chain at 0x40, tier-2 chains after it
        leaves1 = chain([ic.pack_row('SLUPSK', 0, 0, 0, leaf=True)], 0x40 // 2, True)
        leaves2 = chain([ic.pack_row('KOBYLNICA', 0, 0, 0, leaf=True)], 0x40 // 2, True)
        o1, o2 = 0x100, 0x100 + len(leaves1)
        tier1 = chain([ic.pack_row('SLUPSK', o1 // 2, len(leaves1) // 2, 0),
                       ic.pack_row('CZYZEW-OSADA', o2 // 2, len(leaves2) // 2, 1)], 0)
        top = chain([ic.pack_row('POLAND', 0x40 // 2, len(tier1) // 2, 0)], 0)
        for off, blob in ((0, top), (0x40, tier1), (o1, leaves1), (o2, leaves2)):
            d[base + off:base + off + len(blob)] = blob
        frames.append((lang, base, (o2 + len(leaves2)) // 2))
    tab = 0x1800
    struct.pack_into('>I', d, VOLUME, (tab // 0x800) << 8)
    for i, (lang, base, tot) in enumerate(frames):
        struct.pack_into('>HIIIHHBB', d, tab + 26 * i, 0xffff if i == len(frames) - 1 else i + 1,
                         ((base // 0x800) << 8) | ((base % 0x800) // 0x100), tot, 0, 0, 0, lang, 1)
    rules = [{'old': 'CZYZEW-OSADA', 'new': 'CZYZEW', 'tier': 1},
             {'old': 'SLUPSK', 'new': 'REDZIKOWO', 'tier': 1, 'parent': 'POLAND'}]
    new, done = rename(bytes(d), 616, rules)
    assert sorted(x[4] for x in done) == ['chain moved', 'chain moved', 'in place', 'in place'], done
    for _e, lang, base, tot in frame_table(new):
        country = ic.read_list(new, base)[0]
        tier1 = ic.children(new, base, country)
        assert [name_of(r) for r in tier1] == ['REDZIKOWO', 'CZYZEW'], [name_of(r) for r in tier1]
        assert [name_of(r) for r in ic.children(new, base, tier1[0])] == ['SLUPSK']      # the leaf keeps its name
        assert [name_of(r) for r in ic.children(new, base, tier1[1])] == ['KOBYLNICA']
        assert base + country.roff * 2 >= base + 0x100 and tot * 2 > 0x100            # moved past the old end
        leaves = base + tier1[0].roff * 2
        assert struct.unpack_from('>I', new, chain_end(new, leaves) - 4)[0] == country.roff     # back-link follows
    print('icode_rename selftest OK')
    return 0


def main(argv):
    if '--selftest' in argv:
        return selftest()
    src, dest = argv[0], argv[1]
    iso = int(argv[argv.index('--iso') + 1])
    rules = json.load(open(argv[argv.index('--rules') + 1]))
    if not src.endswith('.img'):
        new, done = rename(open(src, 'rb').read(), iso, rules)
        with open(dest, 'wb') as f:
            f.write(new)
    else:               # a card image: its REFER001/ICODE001.DAT, written to the folder dest as the card stores it
        import card_pack
        import fatread
        with fatread.Fat32(src) as fs:
            try:
                data, packed = fs.read('/REFER001/ICODE001.DAT'), False
            except FileNotFoundError:
                data, packed = card_pack.unwrap(fs.read('/REFER001/ICODE001.DAT.cmp'), fs.read('/REFER001/ICODE001.DAT.ind')), True
        new, done = rename(data, iso, rules)
        os.makedirs(dest, exist_ok=True)
        name = 'ICODE001.DAT'
        with open(os.path.join(dest, name), 'wb') as f:
            f.write(new)
        files = {'REFER001/' + name: name}
        if packed:
            c, i = card_pack.wrap(new)
            for x, blob in (('cmp', c), ('ind', i)):
                with open(os.path.join(dest, '%s.%s' % (name, x)), 'wb') as f:
                    f.write(blob)
            files = {'REFER001/%s.%s' % (name, x): '%s.%s' % (name, x) for x in ('cmp', 'ind')}
        with open(os.path.join(dest, 'card.json'), 'w') as f:
            json.dump({'files': files, 'index': {'REFER001:' + name: len(new)}}, f, indent=1)
    for lang, tier, old, nm, how in done:
        print('language %d: %s -> %s (%s)' % (lang, old, nm, how))
    missing = [r['old'] for r in rules if not any(x[2] == r['old'] for x in done)]
    if missing:
        print('not found: %s' % ', '.join(missing))
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
