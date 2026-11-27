#!/usr/bin/env python3
"""Parse Enhanced Voting "All Results Precinct" xlsx exports (2026 general)
into openelections per-county precinct CSVs.

Shape (identical across counties; Dominion/Enhanced Voting export):
  Summary Results, Summary Results by Group,
  Precinct Results, Precinct Results by Group
Rows: Precinct | Office Name | Contest ID | Ballot Name | Choice ID | Party
      [Group] | Total

Every contest prints Ballots Cast / Over Votes / Under Votes / Write-in as
Ballot Names; candidate rows carry vote-method Group rows in the
"Precinct Results by Group" sheet (Election Day / AV Counting Boards /
Early Voting).  Ballots Cast is emitted once per precinct from the
Governor contest (top non-straight-party contest).  Registered Voters is
not carried by this export and is not invented.

Usage:
  python src/enhanced_voting_xlsx_parser.py <xlsx> <county> <out.csv> [--verify]
"""
import sys
import csv
import re
from collections import defaultdict

import openpyxl

GROUP_MAP = {
    'Election Day': 'election_day',
    'AV Counting Boards': 'av_counting_boards',
    'Early Voting': 'early_voting',
    # Kalamazoo labels absentee-voting boards 'Absentee'
    'Absentee': 'absentee',
}

PARTIES = {
    'Democrat': 'DEM',
    'Republican': 'REP',
    'Libertarian': 'LIB',
    'Green': 'GRN',
    'U.S. Taxpayers': 'UST',
    'Natural Law': 'NLP',
    'Working Class': 'WCP',
    'No Party Affiliation': 'NPA',
}

PARTIES.update({   # straight-party ballot names (CSV variant prints these)
    'Democratic Party': 'DEM',
    'Republican Party': 'REP',
    'Libertarian Party': 'LIB',
    'Green Party': 'GRN',
    'U.S. Taxpayers Party': 'UST',
    'Natural Law Party': 'NLP',
    'Working Class Party': 'WCP',
    'No Party Affiliation Party': 'NPA',
})

HEADER = ['county', 'precinct', 'office', 'district', 'party', 'candidate',
          'election_day', 'av_counting_boards', 'early_voting', 'votes']

NON_CANDIDATE_NAMES = {'Ballots Cast', 'Over Votes', 'Under Votes'}


def norm(s):
    return ' '.join(str(s or '').split())


def norm_cand(s):
    c = norm(s)
    return 'Write-In' if c.lower() == 'write-in' else c


def map_office(name):
    """Return (office, district) for a contest name."""
    name = norm(name)
    if name == 'Governor and Lieutenant Governor':
        return 'Governor', ''
    if name == 'United States Senator':
        return 'U.S. Senate', ''
    if name == 'Member of the State Board of Education':
        return 'State Board of Education', ''
    if name in ('Straight Party Ticket', 'Straight Party'):
        return 'Straight Party', ''
    m = re.match(r'^Representative in Congress (\d+)(?:st|nd|rd|th) District$',
                 name, re.I)
    if m:
        return 'U.S. House', m.group(1)
    m = re.match(r'^State Senator\s*(\d+)(?:st|nd|rd|th) District$', name, re.I)
    if m:
        return 'State Senate', m.group(1)
    m = re.match(r'^Representative in State Legislature '
                 r'(\d+)(?:st|nd|rd|th) District$', name, re.I)
    if m:
        return 'State House', m.group(1)
    return name, ''


def read_sheet(ws):
    """Rows as dicts keyed by normalized header."""
    rows = ws.iter_rows(values_only=True)
    hdr = [norm(h) for h in next(rows)]
    out = []
    for r in rows:
        if all(c is None or str(c).strip() == '' for c in r):
            continue
        out.append({hdr[i]: r[i] for i in range(len(hdr)) if i < len(r)})
    return out


def read_wb(path):
    wb = openpyxl.load_workbook(path, read_only=True)
    contest_order = []          # (office, district) keys in printed order
    summary_totals = {}         # (office, dist, cand) -> (party_name, total)
    for row in read_sheet(wb['Summary Results']):
        key = map_office(row['Office Name'])
        if key not in contest_order:
            contest_order.append(key)
        cand = norm_cand(row['Ballot Name'])
        summary_totals.setdefault(key + (cand,),
                                  (norm(row['Party']), int(row['Total'] or 0)))

    totals = {}                 # (precinct, office, dist, cand) -> total
    precinct_order = []
    for r in read_sheet(wb['Precinct Results']):
        if 'Precinct' not in r:
            continue
        p = norm(r['Precinct'])
        if p not in precinct_order:
            precinct_order.append(p)
        key = map_office(r['Office Name'])
        cand = norm_cand(r['Ballot Name'])
        totals[(p,) + key + (cand,)] = int(r['Total'] or 0)

    bd = defaultdict(dict)      # (p, office, dist, cand) -> groupcol: total,
    #                             None-valued cells are kept as None so the
    #                             builder can distinguish "0 printed" from
    #                             "no group detail printed"
    for r in read_sheet(wb['Precinct Results by Group']):
        if 'Precinct' not in r:
            continue
        grp = norm(r['Group'])
        if grp not in GROUP_MAP:
            raise SystemExit(f'Unknown group {grp!r} in {path}')
        p = norm(r['Precinct'])
        key = map_office(r['Office Name'])
        cand = norm_cand(r['Ballot Name'])
        raw = r['Total']
        col = GROUP_MAP[grp]
        if raw is None or str(raw).strip() == '':
            bd[(p,) + key + (cand,)][col] = None
        else:
            bd[(p,) + key + (cand,)][col] = int(raw or 0)
    return contest_order, summary_totals, totals, precinct_order, bd


def breakdown(bdrow, total):
    """Group columns for a row, honoring absent group detail.

    A candidate row can print group totals for every method (normal), or
    leave them all blank while the contest total is printed (source
    phenomenon, e.g. Saginaw's Marion/Spaulding/Zilwaukee precincts).
    Non-contiguous blanks that sum to the total are zero-filled; any
    other blank set is emitted with no breakdown columns at all so the
    row stays source-faithful and passes vote_breakdown_totals.
    """
    vals = {k: v for k, v in bdrow.items()}
    if vals and all(v is None for v in vals.values()):
        return {}
    given = [v for v in vals.values() if v is not None]
    if len(given) < len(vals) and sum(given) == (total or 0):
        vals = {k: (0 if v is None else v) for k, v in vals.items()}
    elif len(given) < len(vals):
        return {}
    return vals


def read_wb_csv(path):
    """Read the contest,choice,precinct,total CSV variant (Kent/Leelanau
    2026 general).  No party column and no vote-method groups."""
    import csv as _csv
    contest_order = []
    summary_totals = {}
    totals = {}
    precinct_order = []
    bd = {}
    with open(path, newline='', encoding='utf-8-sig') as fh:
        for r in _csv.reader(fh):
            if not r or not r[0].strip():
                continue
            if r[0].strip().lower() == 'contest':
                continue
            contest = norm(r[0])
            key = map_office(contest)
            if key not in contest_order:
                contest_order.append(key)
            cand = norm_cand(r[1])
            p = norm(r[2])
            if p not in precinct_order:
                precinct_order.append(p)
            # no countywide summary exists in this variant; candidate lists
            # come straight from the precinct rows
            totals[(p,) + key + (cand,)] = int(r[3] or 0)
    return contest_order, summary_totals, totals, precinct_order, bd


def read(path):
    if path.endswith('.csv'):
        return read_wb_csv(path)
    return read_wb(path)


def build(county, path):
    contest_order, summary_totals, totals, precinct_order, bd = read(path)
    cands = defaultdict(list)   # contest key -> [candidate, ...]
    if summary_totals:
        for (off, dist, cand) in summary_totals:
            if cand in NON_CANDIDATE_NAMES:
                continue
            if cand not in cands[(off, dist)]:
                cands[(off, dist)].append(cand)
    else:   # CSV variant: candidate order from the precinct rows
        for (p, off, dist, cand) in totals:
            if cand in NON_CANDIDATE_NAMES:
                continue
            if cand not in cands[(off, dist)]:
                cands[(off, dist)].append(cand)

    rows = []
    for p in precinct_order:
        bc = totals.get((p, 'Governor', '', 'Ballots Cast'))
        if bc is None:
            # cross-county precincts vote only in the shared contests;
            # fall back to the largest Ballots Cast printed for the row
            vals = [t for (pp, o, d, c), t in totals.items()
                    if pp == p and c == 'Ballots Cast']
            bc = max(vals) if vals else None
        if bc is None:
            raise SystemExit(f'{county}: no Ballots Cast for {p!r}')
        rows.append([county, p, 'Ballots Cast', '', '', '', '', '', '', bc])
        for (off, dist) in contest_order:
            for cand in cands[(off, dist)]:
                t = totals.get((p, off, dist, cand))
                if t is None:
                    continue        # contest not on this ballot style
                if off == 'Straight Party':
                    src = summary_totals.get((off, dist, cand), ('',))[0]
                    party = PARTIES.get(src, '') or PARTIES.get(cand, '')
                else:
                    info = summary_totals.get((off, dist, cand), ('', ''))
                    src = info[0]
                    party = PARTIES.get(src, src)
                b = breakdown(bd.get((p, off, dist, cand), {}), t)
                rows.append([county, p, off, dist, party, cand,
                             b.get('election_day', ''),
                             b.get('av_counting_boards', ''),
                             b.get('early_voting', ''), t])
    return rows


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('xlsx')
    ap.add_argument('county')
    ap.add_argument('out')
    ap.add_argument('--verify', action='store_true')
    args = ap.parse_args()
    rows = build(args.county, args.xlsx)
    with open(args.out, 'w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(HEADER)
        w.writerows(rows)
    print(f'wrote {len(rows)} rows to {args.out}')
    if args.verify:
        verify(args.xlsx)


def verify(path, strict=False):
    """1) per-candidate precinct sums vs Summary Results totals (warnings —
    several exports omit a precinct row here and there or carry
    summary-only residuals of 1-2 votes);
       2) per-precinct group sums vs the precinct Total column (strict)."""
    contest_order, summary_totals, totals, precinct_order, bd = read(path)
    diffs = []
    for key, (party, tot) in sorted(summary_totals.items()):
        off, dist, cand = key
        if cand in NON_CANDIDATE_NAMES:
            continue
        totkey = (off, dist, cand)
        s = sum(v for k, v in totals.items() if k[1:] == totkey)
        if abs(s - tot) > 0:
            diffs.append(f'{off}|{dist} | {cand}: precinct sums {s} '
                         f'!= summary {tot} (diff {s - tot})')
    problems = []
    for (p, off, dist, cand), t in totals.items():
        if cand in NON_CANDIDATE_NAMES:
            continue
        b = breakdown(bd.get((p, off, dist, cand), {}), t)
        if b and sum(b.values()) != t:
            problems.append(f'{p}|{off}|{dist}|{cand}: groups '
                            f'{sum(b.values())} != total {t}')
    if diffs:
        print(f'{len(diffs)} candidate-sum diffs vs summary (review):')
        for d in diffs[:40]:
            print(' ', d)
    if problems:
        print(f'{len(problems)} PROBLEMS:')
        for p in problems[:50]:
            print(' ', p)
        sys.exit(1)
    print('verify OK')


if __name__ == '__main__':
    main()
