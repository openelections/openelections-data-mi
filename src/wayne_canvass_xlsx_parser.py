#!/usr/bin/env python3
"""Parse Wayne County's "Precinct Detail Canvass" xlsx (Nov 2026 general)
into a per-county precinct CSV.

The workbook is one wide precinct-canvass grid flowed across sheets:
'Document map' + 'Sheet2'.. Each sheet repeats every precinct's turnout
zone ('Registered Voters', 'Voters Cast', 'Turnout (%)') and the five
method rows Early Voting / Election Day / Absentee / Pre-Process Absentee
/ Total, with a slice of choice columns after the turnout zone.  A
contest's columns CONTINUE across consecutive sheets (multi-candidate
contests are split mid-list, and continuation sheets re-print the same
title and start with 'Write-ins'/'Total Votes').  Each sheet's title cell
lists the vote numbers of the contests starting on that sheet ('1 A
2 B'); stacked contests each end in their own 'Total Votes' column.

Emission follows the Wayne 2024 general convention: candidate column
before party, breakdown columns early_voting / election_day / absentee /
pre_process_absentee, 'Ballots Cast' once per precinct, and
straight-party candidates named 'Democratic', 'Republican', ...

Usage:
  python src/wayne_canvass_xlsx_parser.py <xlsx> <out.csv> [--verify]
"""
import argparse
import csv
import re
import sys
from collections import OrderedDict

PARTY_CODES = {'DEM': 'DEM', 'REP': 'REP', 'LIB': 'LIB', 'GRN': 'GRN',
               'UST': 'UST', 'WCP': 'WCP', 'NLP': 'NLP'}
METHODS = ('Early Voting', 'Election Day', 'Absentee', 'Pre-Process Absentee',
           'Total')
BD_ORDER = ['early_voting', 'election_day', 'absentee', 'pre_process_absentee']
CAND_PARTIES = {
    'Democratic Party': 'DEM', 'Republican Party': 'REP',
    'Libertarian Party': 'LIB', 'Green Party': 'GRN',
    'U.S. Taxpayers Party': 'UST', 'Working Class Party': 'WCP',
    'Natural Law Party': 'NLP',
}
SP_NAMES = {'DEM': 'Democratic', 'REP': 'Republican', 'LIB': 'Libertarian',
            'GRN': 'Green', 'UST': 'U.S. Taxpayers', 'WCP': 'Working Class',
            'NLP': 'Natural Law'}
FLIP_OFFICES = ('Mayor', 'City Clerk', 'Assessor', 'Constable')

HEADER = ['county', 'precinct', 'office', 'district', 'candidate', 'party',
          'votes', 'early_voting', 'election_day', 'absentee',
          'pre_process_absentee']
LEFT_ZONE = {'registered voters', 'voters cast', 'turnout (%)'}
COUNTY = 'Wayne'


def norm(s):
    return ' '.join(str(s or '').split())


def cell(raw, i, j):
    if i >= len(raw) or j >= len(raw[i]):
        return ''
    v = norm(raw[i][j])
    return '' if v == 'None' else v


def celli(v):
    try:
        return int(v.replace(',', ''))
    except (ValueError, AttributeError):
        return 0


def map_office(title):
    m = re.match(r'^\d+\s+Representative in Congress District (\d+)$', title)
    if m:
        return 'U.S. House', m.group(1)
    m = re.match(r'^\d+\s+State Senator District (\d+)$', title)
    if m:
        return 'State Senate', m.group(1)
    m = re.match(r'^\d+\s+State Representative (\d+)(?:st|nd|rd|th) District$',
                 title)
    if m:
        return 'State House', m.group(1)
    title = re.sub(r'^\d+\s+', '', title)
    if title == 'Governor and Lieutenant Governor':
        return 'Governor', ''
    if title == 'United States Senator':
        return 'U.S. Senate', ''
    if title.startswith('Member of the State Board of Education'):
        return 'State Board of Education', ''
    if title == 'Straight Party Ticket':
        return 'Straight Party', ''
    m = re.match(r'^(%s) - (.+)$' % '|'.join(FLIP_OFFICES), title)
    if m:
        return f'{m.group(2).strip()} {m.group(1)}', ''
    return title, ''


def sheet_layout(raw):
    """Return (title, precincts, choice columns) for one sheet.

    precincts: OrderedDict precinct -> {'rv': int, 'vc': int,
                'method': {label: {col: int}}}
    choice columns: list of (col, name) after the turnout zone.
    """
    title = ''
    hdr = None
    for i, r in enumerate(raw):
        cells = [norm(c) for c in r[:8]]
        if 'Registered Voters' in cells:
            hdr = i
            break
    if hdr is None:
        return None
    for i in range(hdr):
        t = cell(raw, i, 2)
        if t:
            title = t
    precincts = OrderedDict()
    cols = []
    for j in range(len(raw[hdr])):
        name = cell(raw, hdr, j)
        if not name or name.lower() in LEFT_ZONE:
            continue
        cols.append((j, name))
    for i in range(hdr + 1, len(raw)):
        p = cell(raw, i, 0)
        if not p:
            continue
        low = p.lower()
        if low.startswith('total -') or low.startswith('contest total'):
            # per-method and contest aggregate rows at the sheet bottom;
            # not precincts.  Verification covers the same ground via
            # the aggregate rows themselves.
            agg = precincts.setdefault('__agg__', {'rv': None, 'vc': None,
                                                   'method': {},
                                                   'aggregate': True})
            label = re.match(r'Total - (.+)', p, re.I)
            key = label.group(1) if label else ('Contest Total' if
                                                low.startswith('contest')
                                                else p)
            vals = agg['method'].setdefault(key, {})
            for j, name in cols:
                vals[j] = celli(cell(raw, i, j))
            continue
        b = precincts.setdefault(p, {'rv': None, 'vc': None, 'method': {}})
        b['rv'] = cell(raw, i, 2) or b['rv']
        b['vc'] = cell(raw, i, 3) or b['vc']
        method = cell(raw, i, 1)
        if not method:
            continue
        if method not in METHODS:
            continue
        vals = b['method'].setdefault(method, {})
        for j, name in cols:
            vals[j] = celli(cell(raw, i, j))
    return title, precincts, cols


def candidate_groups(cols):
    """Split the named columns into maximal candidate runs; a run ends at
    its 'Total Votes' column (or is an unterminated head)."""
    names = [(col, name) for col, name in cols
             if name not in ('Total Votes',)]
    tvs = [col for col, name in cols if name == 'Total Votes']
    runs = []
    prev = None
    for tv in tvs:
        run = [c for c, _ in names if (prev is None or c > prev) and c < tv]
        runs.append({'cands': [(c, dict(names)[c]) for c in run],
                     'tv': tv})
        prev = tv
    tail = [c for c, _ in names if c > (prev if prev is not None else -1)]
    if tail:
        runs.append({'cands': [(c, dict(names)[c]) for c in tail],
                     'tv': None})
    return runs


def split_contest_titles(title, count=None):
    """'1 A    2 B' -> segment titles on standalone vote-number markers.

    Markers can collide with office text ('Article 5 General Finance',
    'District 2 Trustee'), so when `count` is given, of all boundary
    subsets that yield exactly `count` segments the one with the longest
    shortest segment wins."""
    positions = [m.start() for m in re.finditer(r'\s+(?=[2-9]\s)', title)]

    def cut(pts):
        parts, prev = [], 0
        for p in pts:
            parts.append(title[prev:p])
            prev = p + 1
        parts.append(title[prev:])
        return [re.sub(r'^\d+\s+', '', p).replace('\n', ' ').strip()
                for p in parts if p.strip()]

    if count is None or len(positions) <= count - 1:
        return cut(positions)
    import itertools
    best, best_score = None, None
    for pts in itertools.combinations(positions, count - 1):
        segments = cut(pts)
        score = min(len(s.split()) for s in segments)
        if best_score is None or score > best_score:
            best, best_score = segments, score
    return best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('xlsx')
    ap.add_argument('out')
    ap.add_argument('--verify', action='store_true')
    ap.add_argument('--verbose', action='store_true')
    args = ap.parse_args()
    import openpyxl
    wb = openpyxl.load_workbook(args.xlsx, read_only=True)
    problems = []
    sheets = OrderedDict()
    for sn in wb.sheetnames:
        if sn == 'Document map' or not sn.startswith('Sheet'):
            continue
        raw = [list(r) for r in wb[sn].iter_rows(values_only=True)]
        layout = sheet_layout(raw)
        if layout is None:
            problems.append(f'{sn}: no contest header found')
            continue
        title, precincts, cols = layout
        if not title:
            problems.append(f'{sn}: no contest title')
            continue
        sheets[sn] = (title, precincts, cols)

    # stitch contests across sheets
    contests = []
    open_c = None   # {'title', 'specs': [(sn, col, name)]}
    for sn, (title, precincts, cols) in sheets.items():
        runs = candidate_groups(cols)
        starts = len(runs) - (1 if open_c is not None else 0)
        segments = split_contest_titles(title, max(starts, 1))
        si = 0
        if starts <= 0:
            # continuation-only sheet: its title re-lists the open contest
            if segments and open_c is not None and \
                    norm(open_c['title']) != norm(segments[0]):
                problems.append(f'{sn}: title {title!r} does not match '
                                f'open contest {open_c["title"]!r}')
            si = len(segments)   # all segments belong to the kept contest
            if not runs and open_c is None and not segments:
                continue
        elif starts == 1 and len(segments) > 1:
            # the vote-number split split one title into pieces; use it whole
            segments = [re.sub(r'^\d+\s+', '', title).strip()]
        elif starts > len(segments):
            problems.append(f'{sn}: {starts} start groups but only '
                            f'{len(segments)} title segments ({title!r})')
        for gi, run in enumerate(runs):
            if gi == 0 and open_c is not None:
                c = open_c
                open_c = None
            else:
                if si >= len(segments):
                    problems.append(f'{sn}: no title for group {gi} '
                                    f'({[n for _, n in run["cands"]][:3]})')
                    continue
                c = {'title': segments[si], 'specs': []}
                si += 1
                contests.append(c)
            c['specs'].extend((sn, col, name) for col, name in run['cands'])
            if run['tv'] is not None:
                c['tv'] = (sn, run['tv'])
            elif gi == len(runs) - 1:
                open_c = c
            else:
                problems.append(f'{sn}: unfinished group mid-sheet')
        if open_c is None and si < len(segments):
            problems.append(f'{sn}: {len(segments) - si} unused title '
                            f'segments ({segments[si:]})')
    if open_c is not None:
        problems.append(f'contest left open at EOF: {open_c["title"]}')

    rows = []
    state = {}
    for c in contests:
        if 'tv' not in c:
            problems.append(f'contest without Total Votes: {c["title"]}')
            continue
        rows.extend(emit_contest(c, sheets, state, problems))
    notes = [p for p in problems if 'RV mismatch' in p]
    problems = [p for p in problems if 'RV mismatch' not in p]
    if problems:
        for p in problems[:40]:
            print(p)
        sys.exit(1)
    if notes:
        # District-restricted sheets re-print precincts split among
        # districts (state/national/school seats) carrying only that
        # district's share of the poll-book counts — the RV row for those
        # precincts comes from the county-wide straight-party sheet, so
        # per-sheet RV differences here are the source's own split
        # behavior, not a parse error.
        print(f'{len(notes)} split-precinct RV notes (not fatal)')
        if args.verbose:
            for p in notes:
                print(' ', p)
    with open(args.out, 'w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(HEADER)
        w.writerows(rows)
    print(f'wrote {len(rows)} rows to {args.out}')


def emit_contest(c, sheets, state, problems):
    tv_sheet, tv_col = c['tv']
    _, precincts, _ = sheets[tv_sheet]
    title = c['title']
    office, district = map_office(title)
    is_sp = office == 'Straight Party'
    out_rows = []
    for precinct, b in precincts.items():
        if b.get('aggregate'):
            continue
        if ('rv', precinct) not in state:
            state[('rv', precinct)] = b['rv']
            out_rows.append([COUNTY, precinct, 'Registered Voters', '', '',
                             '', b['rv']] + [''] * 4)
            out_rows.append([COUNTY, precinct, 'Ballots Cast', '', '', '',
                             b['vc']] + [''] * 4)
        else:
            prev = state[('rv', precinct)]
            if prev not in (None, '') and b['rv'] not in (None, '') and \
                    prev != b['rv']:
                problems.append(f'{precinct}: RV mismatch {prev} vs {b["rv"]}')
        total_row = b['method'].get('Total', {})
        cand_sum = 0
        for sn, col, name in c['specs']:
            src = sheets[sn][1].get(precinct) or {}
            m = src.get('method', {})
            bd = {}
            for label, colname in zip(METHODS[:4], BD_ORDER):
                bd[colname] = m.get(label, {}).get(col, 0)
            # each candidate's Total comes from the sheet that carries
            # its own column (continuation sheets carry it too)
            votes = m.get('Total', {}).get(col)
            if votes is None:
                votes = total_row.get(col)
            tsum = sum(bd.values())
            if votes is None:
                votes = tsum
                if tsum:
                    problems.append(f'{title} {precinct} {name}: no Total '
                                    f'value, using method sum {tsum}')
            cand_sum += votes
            cand, party = name, ''
            m2 = re.match(r'^(%s) - (.+)$' % '|'.join(PARTY_CODES), name)
            if m2:
                party, cand = m2.group(1), m2.group(2)
            else:
                m3 = re.match(r'^NP - (.+)$', name)
                if m3:
                    cand = m3.group(1)
            if cand.lower() == 'write-ins':
                cand, party = 'Write-In', ''
            if is_sp and party:
                cand = SP_NAMES.get(party, cand)
            out_rows.append([COUNTY, precinct, office, district, cand, party,
                             votes] + [bd[k] for k in BD_ORDER])
        tv = total_row.get(tv_col)
        if tv is not None and cand_sum != tv:
            problems.append(f'{title} {precinct}: candidate sum {cand_sum} '
                            f'!= Total Votes {tv}')
    # the sheet-bottom 'Total - <method>' / 'Contest Total' aggregate rows
    # verify the contest's columns against each spec sheet's own sums
    for sn, col, name in c['specs']:
        agg = sheets[sn][1].get('__agg__')
        if agg is None:
            continue
        for label, kind in (('Early Voting', BD_ORDER[0]),
                            ('Election Day', BD_ORDER[1]),
                            ('Absentee', BD_ORDER[2]),
                            ('Pre-Process Absentee', BD_ORDER[3]),
                            ('Contest Total', 'votes')):
            avals = agg['method'].get(label, {})
            if not avals:
                continue
            s = 0
            found = False
            for pinfo in sheets[sn][1].values():
                if pinfo.get('aggregate'):
                    continue
                vals = pinfo['method'].get(label, {})
                if col in vals:
                    s += vals[col]
                    found = True
            a = avals.get(col)
            if found and a is not None and a != s:
                problems.append(f'{title} {sn} {name} {label}: '
                                f'precinct sum {s} != aggregate {a}')
    return out_rows


if __name__ == '__main__':
    main()
