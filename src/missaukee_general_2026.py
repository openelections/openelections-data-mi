#!/usr/bin/env python3
"""Parse Missaukee County November 2026 general 'Official Results
Spreadsheet' (5-page transposed CENR-style grid, text layer).

Layout: rows are precincts (Reg Voters, % of poll, ballots-cast Book on
page 0), columns are contest x candidate.  Column headers are mirrored
vertical candidate names (rotated 270) plus a party-code row ('Dem Rep
Lib ...') under titled bands ('Governor and Lt Governor (1)' etc).  The
column map is hardcoded from the header geometry (see COLS/verify runs);
cells are matched to their column by x0 window ±13 (cells right-align,
so 4-digit totals start up to ~11pt left of the header band; the window
of pitch >=23 columns disambiguates).

Zero-vote columns print blank for a precinct (a district doesn't cover
it), including the out-of-county precinct rows ('Wexford County / Clam
Lake', 'Osceola County / Highland Twp / Marion Township', 'Clare County
/ Winterfield Twp') which vote only the McBain school section.  The EV
PCT 1 row (page 0) prints only the Book cell (no Reg/%), and its
registrations are NOT included in the printed county Total while its
Book is.  Per (office, candidate) sums verify against the printed Total
rows per page; page-0 Book 7442 = sum of precinct Ballots Cast.
"""
import argparse
import collections
import csv
import re
import sys

import pdfplumber

SRC = ('/Users/dwillis/code/openelections-sources-mi/2026/general/'
       'Missaukee County Nov 2026 General Official Results Spreadsheet.pdf')
NUM = re.compile(r'^\d[\d,]*$')
KNOWN = {
    'Aetna', 'Bloomfield', 'Butterfield', 'Caldwell', 'Clam Union',
    'Enterprise', 'Forest', 'Holland', 'Lake', 'Lake City', 'McBain',
    'Norwich', 'Pioneer', 'Reeder', 'Richland', 'Riverside',
    'West Branch', 'EV PCT 1', 'Clam Lake', 'Highland Twp',
    'Marion Township', 'Winterfield Twp',
}
DIVIDERS = {'Wexford County', 'Osceola County', 'Clare County'}
SP_CANDIDATES = [
    ('DEM', 'Democratic'), ('REP', 'Republican'), ('LIB', 'Libertarian'),
    ('UST', 'U.S. Taxpayers'), ('GRN', 'Green'), ('WCP', 'Working Class'),
    ('NL', 'Natural Law'),
]
COLS = {}


def C(page, x0, office, district, party, candidate):
    COLS.setdefault(page, {})[x0] = (office, district, party, candidate)


for x0, (p, n) in zip((216, 237, 261, 283, 304, 325, 346), SP_CANDIDATES):
    C(0, x0, 'Straight Party', '', p, n)
for x0, (p, n) in zip(
        (372, 399, 424, 449, 474),
        zip(('DEM', 'REP', 'LIB', 'UST', 'GRN'),
            ('Benson/Brinks', 'James/DeBoyer', 'Hudson/Parmenter',
             'Brandenburg/Cowper', 'Campbell/Clay'))):
    C(0, x0, 'Governor', '', p, n)
for x0, n in zip((498, 522, 547, 571, 595, 619, 643, 667, 691),
                 ('Adkins', 'Badgley', 'Blackburn', 'Brown', 'Hunt',
                  'Lester', 'Space', 'Stahl', 'Thomas')):
    C(0, x0, 'Governor', '', '', f'{n} Write-In')
for x0, (p, n) in zip(
        (718, 745, 770, 795, 820),
        (('DEM', 'Gilchrist II'), ('REP', 'Forlini'), ('LIB', 'Sloan'),
         ('UST', 'Aughney'), ('GRN', 'Borregard'))):
    C(0, x0, 'Secretary of State', '', p, n)
for x0, (p, n) in zip(
        (847, 873, 899, 924, 949, 974),
        (('DEM', 'Savit'), ('REP', 'Lloyd'), ('LIB', 'Dye'),
         ('UST', 'Ludtke Jr.'), ('GRN', 'Polonowski'), ('NL', 'Dern'))):
    C(0, x0, 'Attorney General', '', p, n)

for x0, (p, n) in zip(
        (133, 161, 185, 208, 231, 252),
        (('DEM', 'El-Sayed'), ('REP', 'Rogers'), ('LIB', 'Chistensen'),
         ('UST', 'Long'), ('GRN', 'Marsh'), ('NL', 'Kristy'))):
    C(1, x0, 'U.S. Senate', '', p, n)
for x0, n in zip((273, 294, 316, 335), ('Davis', 'Huffman', 'Johnson',
                                        'Pawa')):
    C(1, x0, 'U.S. Senate', '', '', f'{n} Write-In')
for x0, (p, n) in zip(
        (360, 386, 412, 438, 464, 490, 516),
        (('DEM', 'Barr'), ('REP', 'Bergman'), ('LIB', 'Satterla'),
         ('UST', 'Kovaly'), ('GRN', 'Davenport'), ('WCP', 'Hakola'),
         ('NPA', 'Featherly'))):
    C(1, x0, 'U.S. House', '1', p, n)
C(1, 547, 'State Senate', '36', 'DEM', 'Yonkman')
C(1, 577, 'State Senate', '36', 'REP', 'Hoitenga')
for x0, (p, n) in zip((607, 633, 658),
                      (('DEM', 'Teeter'), ('REP', 'Borton'),
                       ('LIB', 'Tillman'))):
    C(1, x0, 'State House', '105', p, n)
for x0, (p, n) in zip(
        (686, 713, 741, 768, 793, 814, 835, 856, 878, 900),
        (('DEM', 'Pritchett'), ('DEM', 'Tilley'), ('REP', 'Collins'),
         ('REP', 'Moeggenberg'), ('LIB', 'Essner'), ('UST', 'Mohr II'),
         ('UST', 'Schwartz'), ('GRN', 'Charafeddine'), ('WCP', 'Hering'),
         ('NL', 'Monroe'))):
    C(1, x0, 'State Board of Education', '', p, n)
C(1, 925, 'State Board of Education', '', '', 'Strickland Write-In')

for x0, (p, n) in zip(
        (203, 229, 255, 281, 307, 333),
        (('DEM', 'Brown'), ('DEM', 'Makled'), ('REP', 'Epstein'),
         ('REP', 'Schostak'), ('LIB', 'Chadderdon'), ('UST', 'Maas'))):
    C(2, x0, 'Regent University of Michigan', '', p, n)
for x0, (p, n) in zip(
        (362, 388, 414, 440, 466, 491, 517, 542, 567, 592),
        (('DEM', 'Scott'), ('DEM', 'Zemke'), ('REP', 'Maday'),
         ('REP', 'Victory'), ('LIB', 'Patterson'), ('LIB', 'White'),
         ('UST', 'Jan Sanger'), ('UST', 'John Sanger'),
         ('GRN', 'La Pietra'), ('WCP', 'Ozbek'))):
    C(2, x0, 'Trustee of Michigan State University', '', p, n)
for x0, (p, n) in zip(
        (622, 650, 679, 709, 737, 762, 787, 810, 833, 857),
        (('DEM', 'Akeel'), ('DEM', 'Mack'), ('REP', 'Anuzis'),
         ('REP', 'Murphy'), ('LIB', 'Avery'), ('LIB', 'Van Alstine'),
         ('UST', 'McDonald'), ('GRN', 'Ragan'), ('WCP', 'Roehrig'),
         ('NL', 'Oakford'))):
    C(2, x0, 'Governor of Wayne State University', '', p, n)

C(3, 166, 'County Road Comm', '', 'REP', 'Bisballe')
C(3, 216, 'Butterfield Trustee Term Ending 12/1/28', '', 'REP', 'Davis')
C(3, 262, 'Forest Clerk Term Ending 12/1/28', '', 'DEM', 'Vokes')
C(3, 309, 'Forest Supervisor Term Ending 12/1/28', '', 'REP', 'Peery')
C(3, 359, 'Holland Trustee Term Ending 12/1/28', '', 'REP', 'Kregear')
C(3, 406, 'Richland Clerk Term Ending 12/1/28', '', 'REP', 'Lutke')
C(3, 452, 'West Branch Clerk Term Ending 12/1/28', '', 'REP', 'Ahrens')
for x0, n in zip((492, 520, 548, 577, 605, 633),
                 ('Cavanaugh', 'Hood', 'Howe', 'Morse-Bills', 'Warren',
                  'White')):
    C(3, x0, 'Justice of Supreme Court', '', '', n)
for x0, n in zip((660, 689, 717),
                 ('Kelly (I)', 'Maldonado (I)', 'Rick (I)')):
    C(3, x0, 'Judge Ct Appeals 4th Dist Incumbent', '', '', n)
C(3, 757, 'Judge Circuit Ct. Incumbent', '', '', 'Elmore (I)')
C(3, 809, 'Judge District Ct. Incumbent', '', '', 'Wiggins (I)')
for x0, n in zip((852, 878, 911), ('Ferrigan', 'Furstenau', 'Pearen')):
    C(3, x0, 'Community College Bd Trustee Kirtland', '', '', n)

for x0, n in zip((98, 125), ('Faulkner', 'Maikrzek Jr. Write-In')):
    C(4, x0, 'COOR Board 6 Yr Term', '', '', n)
C(4, 180, 'COOR Board Partial Term Ending 12/31/2030', '', '',
  'Bair Write-In')
for x0, n in zip((233, 256, 279, 302, 325, 348),
                 ('Buning', 'Chapman', 'Diemer', 'Dunlap', 'Herweyer',
                  'Rehklau')):
    C(4, x0, 'Township Library Board Member', '', '', n)
for x0, n in zip((374, 399, 420), ('Halliday', 'Souder', 'Whittington')):
    C(4, x0, 'Local School District Houghton Lake', '', '', n)
for x0, n in zip((445, 469, 492, 515, 539, 565),
                 ('Bridson', 'Hall', 'Rainier', 'Thompson', 'Venhuizen',
                  'Baase Write-In')):
    C(4, x0, 'Local School District Lake City', '', '', n)
for x0, n in zip((587, 606, 628),
                 ('Musselman', 'Sigler', 'Bigelow Write-In')):
    C(4, x0, 'Local School District Manton', '', '', n)
for x0, n in zip((651, 676, 700), ('Abrahamson', 'McLain', 'Voelker')):
    C(4, x0, 'Local School District McBain', '', '', n)
for x0, c in zip((724, 749), ('Yes', 'No')):
    C(4, x0, 'Proposal 26-1', '', '', c)
for x0, c in zip((771, 795), ('Yes', 'No')):
    C(4, x0, 'Proposal 26-2', '', '', c)
for x0, c in zip((822, 851), ('Yes', 'No')):
    C(4, x0, 'Butterfield Fire', '', '', c)
for x0, c in zip((880, 908), ('Yes', 'No')):
    C(4, x0, 'Enterprise Fire', '', '', c)
for x0, c in zip((940, 973), ('Yes', 'No')):
    C(4, x0, 'Houghton Lk', '', '', c)


def pick(xs, x, problems, where, v):
    cands = sorted(xs, key=lambda cx: abs(cx - x))
    d = [abs(c - x) for c in cands[:2]]
    if not d or d[0] > 25:
        problems.append(f'{where}: no column for {v!r}@{round(x)}')
        return None
    if len(d) > 1 and d[1] - d[0] <= 2:
        problems.append(f'{where}: ambiguous cell {v!r}@{round(x)} '
                        f'({cands[0]} vs {cands[1]})')
    return cands[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    args = ap.parse_args()

    out_rows = []
    problems = []
    totals = collections.defaultdict(dict)   # (page, col x0) -> value
    p = pdfplumber.open(SRC)
    for pi, page in enumerate(p.pages):
        words = page.extract_words(x_tolerance=1.5)
        colmap = COLS[pi]
        xs = sorted(colmap)
        twps = [w['top'] for w in words
                if w['text'].startswith('Twp') and w['x0'] < 160
                and w['top'] < 400]
        y0 = max(twps) + 2 if twps else 0
        meta_cut = 135 if pi == 0 else 0
        data_cut = xs[0] - 12

        rows = []   # [label, y, metas, {x0: word}]
        buf = []
        cur = None
        for y in sorted({round(w['top']) for w in words if
                         round(w['top']) > y0}):
            grp = sorted((w for w in words if round(w['top']) == y),
                         key=lambda w: w['x0'])
            if cur is not None and y - cur[1] <= 4:
                grp = cur[2] + grp
                buf = cur[3] + buf if cur[3] else buf
            cur = None
            metas, data, alphas = [], [], []
            for w in grp:
                if NUM.match(w['text']):
                    if w['x0'] < meta_cut:
                        metas.append(w)
                    elif w['x0'] >= data_cut:
                        data.append(w)
                    else:
                        alphas.append(w['text'])
                elif '%' in w['text']:
                    continue
                else:
                    alphas.append(w['text'])
            label = ' '.join(buf + alphas).strip()
            buf = []
            if not data:
                if label in DIVIDERS:
                    continue
                buf = alphas
                continue
            rows.append((label, y, [w['text'] for w in metas],
                         [w['text'] for w in data],
                         [w['x0'] for w in data]))
        # emit
        for label, y, metas, vals, vx in rows:
            if label == 'Total':
                if metas:
                    totals[(pi, 'meta')] = metas
                for v, x in zip(vals, vx):
                    hit = pick(xs, x, problems, f'p{pi} Total', v)
                continue
            if label not in KNOWN:
                problems.append(f'p{pi} unknown label {label!r} '
                                f'(y={y})')
                continue
            if pi == 0 and metas:
                v = int(metas[-1].replace(',', ''))
                out_rows.append(['Missaukee', label, 'Ballots Cast', '',
                                 '', '', v])
                if len(metas) == 2:
                    out_rows.append(['Missaukee', label,
                                     'Registered Voters', '', '', '',
                                     int(metas[0].replace(',', ''))])
            bycol = collections.defaultdict(list)
            for v, x in zip(vals, vx):
                hit = pick(xs, x, problems, f'p{pi} {label}', v)
                if hit is None:
                    continue
                bycol[hit].append((abs(hit - x), v))
            for hit, cells in bycol.items():
                if len(cells) > 1:
                    cells.sort()
                    for d, v in cells[1:]:
                        problems.append(f'p{pi} {label}: dropped '
                                        f'duplicate cell {v!r} in col '
                                        f'{hit} (stray source cell)')
                v = cells[0][1]
                office, district, party, cand = colmap[hit]
                out_rows.append(['Missaukee', label, office, district,
                                 party, cand,
                                 int(v.replace(',', ''))])

    # ---- verification sums
    cand_sums = collections.defaultdict(int)
    bc = 0
    for r in out_rows:
        if r[2] == 'Ballots Cast':
            if not r[5]:
                bc += int(r[6])
            continue
        if r[2] == 'Registered Voters':
            continue
        cand_sums[(r[2], r[5])] += int(r[6])
    m0 = totals.pop((0, 'meta'), None)
    for (pi, hit), pt_s in sorted(totals.items()):
        office, _, _, cand = COLS[pi][hit]
        s = cand_sums[(office, cand)]
        pt = int(str(pt_s).replace(',', ''))
        if s != pt:
            problems.append(f'p{pi} {office} / {cand}: precinct sum {s} '
                            f'!= Total {pt}')
    if m0:
        printed_bc = int(m0[-1].replace(',', ''))
        if printed_bc != bc:
            problems.append(f'Ballots Cast sum {bc} != printed Total '
                            f'{printed_bc}')
        pr = int(m0[0].replace(',', '')) if len(m0) == 2 else None
        if pr is not None:
            reg = sum(int(r[6]) for r in out_rows
                      if r[2] == 'Registered Voters')
            if reg != pr:
                problems.append(f'Registered Voters sum {reg} != printed '
                                f'Total {pr}')
    with open(args.out, 'w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(['county', 'precinct', 'office', 'district', 'party',
                    'candidate', 'votes'])
        for row in out_rows:
            w.writerow(row)
    print(f'wrote {len(out_rows)} rows to {args.out}')
    print(f'Ballots Cast sum = {bc}')
    for pr in problems:
        print('PROBLEM:', pr, file=sys.stderr)
    print(f'{len(problems)} problems', file=sys.stderr)


if __name__ == '__main__':
    main()
