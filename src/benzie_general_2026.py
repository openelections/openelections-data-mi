#!/usr/bin/env python3
"""Parse Benzie County November 2026 general 'Official Election Results'
(CENR-style transposed grid, text layer, 7 pages: rows = candidates and
proposals; columns = counting groups, countywide TOTAL last).

Columns (vertical names at x0 200-844): each township/city prints an
election-day column plus optional '<name> - AVCB' and '<name> EV'
columns (Almira/Benzonia/Crystal Lake carry AVCBs); several townships
carry their own EV columns, and the two regional early centers print as
'Benzonia/Gilmore/Homestead/Joyfield EV' and 'Lake/Platte EV' (no
township appears in two EV columns); a countywide TOTAL column closes
the grid.  'Grand Traverse'/'Manistee'/'Wexford'/'Grand Total' columns
only fill on multi-county rows ('Benzie Central Schools' spans
counties) and are skipped — the TOTAL column has been verified to sum
exactly the Benzie data columns (Rep in Congress 1st row's columns sum
to its TOTAL 5,586; the Benzie Central Schools rows skip Crystal Lake's
columns, which are Frankfort-Elberta territory, and still balance).

Walk: a contest = the non-data lines accumulated between data rows
(multi-line titles accumulate; 'Vote for N' lines and section lines
(STATE/VILLAGE/SCHOOLS/...) skipped; 'Poll Book Totals' row skipped).
A data row carries numeric words at x0 > 190, each left-aligned to its
column name (callie row centers within 7pt of the column x0s).

Checks: per row, the Benzie-data-column sum == TOTAL.  Emission: one
row per township/city ED column (Benzie, one precinct per jurisdiction;
repo labels 'Almira' ...) with votes = ED + AVCB + EV and breakdown
election_day, absentee(=AVCB), early_voting; party tags normalized to
the repo code set.
"""
import argparse
import collections
import csv
import re
import sys

import pdfplumber

SECTIONS = {'STATE', 'LEGISLATIVE', 'VILLAGE', 'SCHOOLS', 'COUNTY',
            'TOWNSHIP', 'CITY', 'LOCAL SCHOOL DISTRICT', 'COMMUNITY COLLEGE',
            'COUNTYWIDE', 'PORT'}
TOWNS = {'Almira', 'Benzonia', 'Blaine', 'Colfax', 'Crystal Lake',
         'Gilmore', 'Homestead', 'Inland', 'Joyfield', 'Lake', 'Platte',
         'Weldon', 'Honor', 'Elberta', 'Beulah', 'Lake Ann',
         'Benzonia Township', 'Almira Township', 'Blaine Township',
         'Colfax Township', 'Crystal Lake Township', 'Gilmore Township',
         'Homestead Township', 'Inland Township', 'Joyfield Township',
         'Lake Township', 'Platte Township', 'Weldon Township',
         'City of Frankfort', 'Village of Beulah', 'Village of Honor',
         'Village of Lake Ann', 'Village of Elberta'}


def _is_town(label):
    return label in TOWNS


def is_section(label):
    return label.strip() in SECTIONS or \
        label.strip().endswith('SECTION')
PARTY = {'D': 'DEM', 'R': 'REP', 'L': 'LIB', 'UST': 'UST', 'G': 'GRN',
         'WC': 'WC', 'NL': 'NL', 'NPA': 'NPA', 'DEM': 'DEM', 'REP': 'REP'}
DISTRICTS = [
    (re.compile(r'^(?:Rep(?:resentative)? in )?Congress ?- ?'
                r'(\d+)(?:st|nd|rd|th) District$'), 'U.S. House'),
    (re.compile(r'^State Senator ?- ?(\d+)(?:st|nd|rd|th) District$'),
     'State Senate'),
    (re.compile(r'^Rep(?:resentative)? in State Legislature ?--? ?'
                r'(\d+)(?:st|nd|rd|th) District$'), 'State House'),
]
RENAMES = {'Governor and Lt. Governor': 'Governor',
           'Governor and Lieutenant Governor': 'Governor',
           'United States Senator': 'U.S. Senate'}


def _office(title, town):
    t = re.sub(r'\s*[-–]? ?Vote for (?:not |n(?:t)?o more than )?\d+\s*$',
               '', title.strip(), flags=re.I).strip()
    if re.match(r'^(?:President|(?:Partial Term )?Trustee|Treasurer|'
                r'Clerk|Supervisor|Mayor|Assessor|Recorder)\b', t) and \
            town and not re.search(re.escape(town.split()[0]), t):
        t = f'{town} {t}'
    elif town and town.endswith('Township') and not \
            re.search(re.escape(town.split()[0]), t) and \
            not re.match(r'^(?:Benzie|Frankfort|Traverse|Glen Lake)'
                         r'(?: |$)', t):
        t = f'{town} {t}'
    return t


def map_office(title):
    t = ' '.join(title.split())
    for pat, name in DISTRICTS:
        m = pat.match(t)
        if m:
            return name, m.group(1)
    t = re.sub(r'\s*[-–]? ?Vote for (?:not|n(?:t)?o) more than \d+\s*$',
               '', t, flags=re.I).strip()
    R = {'Governor / Lt. Governor': 'Governor',
         'Governor /Lt. Governor': 'Governor',
         'Governor/ Lt. Governor': 'Governor',
         'Governor and Lt. Governor': 'Governor',
         'Governor and Lieutenant Governor': 'Governor',
         'United State Senator': 'U.S. Senate',
         'United States Senator': 'U.S. Senate'}
    return R.get(t, t), ''


def parse_cand(label):
    """(name, party) from '<name> - D' / '<name>- NPA' /
    'Write In - <name>' / 'Yes' / 'No'."""
    m = re.match(r'^Write ?In - (.*)$', label, re.I)
    if m:
        return m.group(1).strip(), ''
    m = re.search(r'[- –] ?([A-Z]{1,3})\s*$', label)
    if m and m.group(1) in PARTY:
        return label[:m.start()].strip(' -'), PARTY[m.group(1)]
    return label.strip(), ''


def build_columns(page):
    heads = [c for c in page.chars if 30 <= c['top'] <= 205]
    bands = collections.defaultdict(list)
    for c in heads:
        bands[round(c['x0'])].append(c)
    cols = []
    for x, bs in sorted(bands.items()):
        bs = sorted(bs, key=lambda c: c['top'])
        txt = ''.join(c['text'] for c in bs).strip()
        m = re.match(r'^([A-Za-z][A-Za-z /-]*)', txt)
        if not m or x < 195:
            continue
        name = m.group(1).strip()
        if len(name) <= 1 and not (730 <= x <= 778):
            continue        # the TOTAL column prints as T/O/T/A/L runs
        cols.append({'x': x, 'raw': name})
    merged = []
    i = 0
    while i < len(cols):
        # the vertical 'TOTAL' name prints as five 1-char clusters
        if i + 4 < len(cols) and \
                [c['raw'] for c in cols[i:i + 5]] == ['T', 'O', 'T', 'A',
                                                      'L']:
            merged.append({'x': cols[i]['x'], 'raw': 'TOTAL'})
            i += 5
            continue
        merged.append(cols[i])
        i += 1
    cols = merged
    # multi-county columns (school rows fill them): TOTAL's single-char
    # name can also collapse into 'T ...' letter runs of other colors
    for c in cols:
        n = re.sub(r'\s+', ' ', c['raw']).strip()
        if n == 'TOTAL':
            c['role'] = 'total'
        elif n.upper().endswith('AVCB'):
            c['role'] = 'avcb'
            c['town'] = re.sub(r'[- ]*AVCB$', '', n, flags=re.I).strip()
        elif n.endswith('EV'):
            c['role'] = 'early'
            c['town'] = re.sub(r'\s*EV\s*\d*$', '', n).strip()
            c['town'] = re.sub(r'\s+7$', '', c['town'])
        elif re.match(r'^Grand (Traverse|Total)$|^Manistee$|^Wexford$', n):
            c['role'] = 'skip'
        else:
            c['role'] = 'ed'
            c['town'] = n
    return cols


def num(v):
    if not v:
        return 0
    v = v.replace(',', '')
    return int(v) if v.isdigit() else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('pdf')
    ap.add_argument('--county', required=True)
    ap.add_argument('--out', required=True)
    args = ap.parse_args()

    p = pdfplumber.open(args.pdf)
    cols = build_columns(p.pages[0])
    data = [c for c in cols if c['role'] != 'skip']
    total_col = next((c for c in cols if c['role'] == 'total'), None)
    ed_cols = [c for c in data if c['role'] == 'ed']
    ev_cols = [c for c in cols if c['role'] == 'early']
    avcb_cols = {c['town']: c for c in cols if c['role'] == 'avcb'}
    rules = sorted({round((r['x0'] + r['x1']) / 2) for r in
                    list(p.pages[0].rects) + list(p.pages[0].lines)
                    if abs(r['x1'] - r['x0']) < 2 and
                    (r['bottom'] - r['top']) > 40})
    spans = list(zip(rules, rules[1:]))

    def col_of(x):
        for a, b in spans:
            if a <= x <= b:
                return a
        return None

    problems = []
    out_rows = []
    contests = []          # (candidate, party, title, by_col, total)
    title_lines = []
    cur_title = None
    cur_town = None

    def assign(row_words):
        by_col = {}
        for w in row_words:
            xx = col_of((w['x0'] + w['x1']) / 2)
            if xx is None:
                problems.append(f'{w["text"]!r}: no column at x='
                                f'{w["x0"]:.0f}')
                continue
            best = min(cols, key=lambda c: abs(c['x'] - xx))
            if abs(best['x'] - xx) > 18:
                problems.append(f'{w["text"]!r}: no column near x={xx}')
                continue
            by_col[round(best['x'])] = w['text'].replace(',', '')
        return by_col

    for page in p.pages:
        groups = collections.defaultdict(list)
        for w in page.extract_words(x_tolerance=2):
            if w['text'].startswith('file://') or \
                    re.fullmatch(r'\d+/\d+', w['text']):
                continue
            groups[round(w['top'])].append(w)
        tops = sorted(groups)
        merged_groups = []
        for t in tops:
            if merged_groups and t - merged_groups[-1][0] <= 2:
                merged_groups[-1] = (merged_groups[-1][0],
                                     merged_groups[-1][1] +
                                     sorted(groups[t], key=lambda w: w['x0']))
                continue
            merged_groups.append((t, sorted(groups[t],
                                            key=lambda w: w['x0'])))
        for t, ws in merged_groups:
            label = re.sub(r'\s+', ' ',
                           ' '.join(w['text'] for w in ws
                                    if w['x0'] < 190)).strip()
            numeric = [w for w in ws if w['x0'] > 190 and
                       re.fullmatch(r'\d[\d,]*', w['text'])]
            if label.startswith('Poll Book Totals'):
                cur_town = None
                continue
            if label.startswith('Benzie County November'):
                continue
            if numeric:
                if not label:
                    continue
                if title_lines:
                    # a new title printed since the previous row
                    cur_title = _office(' '.join(title_lines).strip(),
                                        cur_town)
                    title_lines = []
                title = cur_title
                by_col = assign(numeric)
                total = num(by_col.get(round(total_col['x']))) \
                    if total_col else None
                ben = sum(num(by_col.get(round(c['x'])))
                          for c in data if c['role'] != 'total')
                if total is not None and total != ben:
                    problems.append(f'{title or "(?)"} / {label}: column '
                                    f'sum {ben} != TOTAL {total}')
                name, party = parse_cand(label)
                contests.append((name, party, title, by_col, total))
            else:
                if not label or is_section(label):
                    cur_town = None      # a section resets the jurisdiction
                    continue
                if re.match(r'^Vote for', label, re.I):
                    # consume the pending title into its own contest even
                    # when it prints no data rows (e.g. the Benzie County
                    # Central School Board partial-term contest)
                    cur_title = _office(' '.join(title_lines).strip(),
                                        cur_town)
                    title_lines = []
                    continue
                if _is_town(label):
                    # a jurisdiction header (Benzonia / Honor / Village of
                    # Beulah / Almira Township) prefixes its contests
                    cur_town = label
                    continue
                title_lines.append(label)

    for label, party, title, by_col, total in contests:
        office, district = map_office(title)
        for c in ed_cols:
            town = c['town']
            evc = next((e for e in ev_cols
                        if town in [q.strip() for q in
                                    e['town'].split('/')]), None)
            edv = by_col.get(round(c['x']))
            if edv is None:
                continue    # printed blank: the contest is out of scope
            ev = num(by_col.get(round(evc['x']))) if evc else 0
            avcb = num(by_col.get(round(avcb_cols[town]['x']))) \
                if town in avcb_cols else 0
            out_rows.append([args.county, town, office, district, party,
                             label, num(edv) + ev + avcb, edv, avcb, ev])

    with open(args.out, 'w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(['county', 'precinct', 'office', 'district', 'party',
                    'candidate', 'votes', 'election_day', 'absentee',
                    'early_voting'])
        for r in out_rows:
            w.writerow(r)
    print(f'wrote {len(out_rows)} rows to {args.out}', file=sys.stderr)
    for p_ in problems:
        print('PROBLEM:', p_, file=sys.stderr)
    print(f'{len(problems)} problems', file=sys.stderr)


if __name__ == '__main__':
    main()
