#!/usr/bin/env python3
"""Parse Bay County November 2026 general 'Precinct Results Report
OFFICIAL RESULTS' (ES&S precinct-major: one precinct per page group,
279 pages).

Page lines: banner ('Precinct Results Report OFFICIAL RESULTS' +
'2026 General Election' + 'November 3, 2026 Bay County'), the precinct
label ('Auburn City, Pct 1' / 'Bay City, Ward 1, Pct 1'), and contest
blocks:  TITLE / 'Vote For N' / the column header 'TOTAL Election
Absentee Early | Day Counting Voting | Board' / rows
'<TAG?> <name> total election-day absentee early'
('REP Doug Lloyd 526 512 0 14'; straight-party and Yes/No rows carry no
tag).  The precinct's first block is the Statistics table:

    Registered Voters - Total <n>
    Ballots Cast - Total <t> <ed> <ab> <ev>     (-> the Ballots Cast row)
    Ballots Cast - Blank / Voter Turnout - Total   (skipped)

'Write-In Totals' and the following 'Not Assigned' row print the SAME
counts (the write-in total twice in source); one 'Write-In' row is
emitted.  Per-row arithmetic: ED+AB+EV == total, verified per row and
for Ballots Cast.
"""
import argparse
import collections
import csv
import re
import sys

import pdfplumber

NUM = re.compile(r'^\d[\d,]*$')
ROW4 = re.compile(r'^(?:(?:DEM|REP|LIB|UTP|GRN|NLP|WCP|NPA) )?(.+?) '
                  r'(\d[\d,]*) (\d[\d,]*) (\d[\d,]*) (\d[\d,]*)$')
PRECINCT = re.compile(r'^([A-Z][^0-9]*?), (Ward (\d+), )?Pct (\d+[A-Z]*)$',
                      re.I)
BOILER = re.compile(
    r'^(?:Precinct Results Report OFFICIAL RESULTS|2026 General Election|'
    r'November 3, 2026 Bay County|Vote For \d+|'
    r'TOTAL Election Absentee Early|Day Counting Voting|Board|'
    r'Precinct Summary - )')
STATS = re.compile(r'^(?:Registered Voters - Total|Ballots Cast - Blank|'
                   r'Voter Turnout - Total)')
DISTRICTS = [
    (re.compile(r'^U\.?S\.? Representative (\d+)(?:st|nd|rd|th) District$'),
     'U.S. House'),
    (re.compile(r'^State Senator (\d+)(?:st|nd|rd|th) District$'),
     'State Senate'),
    (re.compile(r'^State Representative (\d+)(?:st|nd|rd|th) District$'),
     'State House'),
]
RENAMES = {'Governor and Lt. Governor': 'Governor',
           'Governor and Lieutenant Governor': 'Governor',
           'United States Senator': 'U.S. Senate'}


def map_office(title):
    t = ' '.join(title.split())
    for pat, name in DISTRICTS:
        m = pat.match(t)
        if m:
            return name, m.group(1)
    return RENAMES.get(t, t), ''


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('pdf')
    ap.add_argument('--county', required=True)
    ap.add_argument('--out', required=True)
    args = ap.parse_args()

    out_rows = []
    problems = []
    precinct = None
    contest = None
    contests_done = collections.Counter()

    def flush_contest():
        nonlocal contest
        if contest is None:
            return
        office, district = map_office(contest['title'])
        for name, total, ed, ab, ev, tag in contest['rows']:
            out_rows.append([args.county, precinct, office, district, tag,
                             name, total, ed, ab, ev])
        if contest.get('writein'):
            w = contest['writein']
            out_rows.append([args.county, precinct, office, district, '',
                             'Write-In', w[0], w[1], w[2], w[3]])
        contests_done[office] += 1
        contest = None

    with pdfplumber.open(args.pdf) as pdf:
        for page in pdf.pages:
            for raw in (page.extract_text(x_tolerance=2) or '').splitlines():
                line = ' '.join(raw.split())
                if not line or BOILER.match(line) or STATS.match(line):
                    continue
                m = re.match(r'^Ballots Cast - Total (\S+) (\S+) (\S+) '
                             r'(\S+)$', line)
                if m:
                    nums = [int(v.replace(',', '')) for v in m.groups()]
                    out_rows.append([args.county, precinct, 'Ballots Cast',
                                     '', '', '', nums[0], nums[1], nums[2],
                                     nums[3]])
                    if sum(nums[1:]) != nums[0]:
                        problems.append(f'{precinct}: Ballots Cast methods '
                                        f'{m.groups()[1:]} != {m.groups()[0]}')
                    continue
                m = PRECINCT.match(line)
                if m:
                    flush_contest()
                    ward = f'Ward {m.group(3)}, ' if m.group(3) else ''
                    label = ' '.join(f'{m.group(1).strip()}, {ward}Precinct '
                                     f'{m.group(4)}'.split())
                    precinct = label
                    continue
                if re.match(r'^\d[\d,]*( \d[\d,]*){3}$', line):
                    # the statistics 'Ballots Cast - Total' wraps its label
                    # off this line on some pages?  skip orphan numbers
                    continue
                if ROW4.match(line) and not NUM.fullmatch(
                        line.split()[-1] if False else '') and contest \
                        is not None:
                    m4 = ROW4.match(line)
                    total, ed, ab, ev = (int(v.replace(',', ''))
                                         for v in m4.groups()[1:])
                    name = m4.group(1)
                    if name == 'Not Assigned':
                        continue  # identical to Write-In Totals
                    if name == 'Write-In Totals':
                        contest['writein'] = (total, ed, ab, ev)
                        continue
                    if ed + ab + ev != total:
                        problems.append(f'{precinct} / {contest["title"]}: '
                                        f'{name}: ED {ed} + AB {ab} + EV '
                                        f'{ev} != {total}')
                    # the row regex ate the party prefix (non-capturing);
                    # recover it from the line
                    tag = ''
                    mt = re.match(r'^(DEM|REP|LIB|UTP|GRN|NLP|WCP|NPA) (.+)$',
                                  raw)
                    if mt:
                        tag = mt.group(1)
                        name = mt.group(2)
                    contest['rows'].append([name, total, ed, ab, ev, tag])
                    continue
                # contest title
                flush_contest()
                contest = {'title': line, 'rows': [], 'writein': None}
    flush_contest()

    with open(args.out, 'w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(['county', 'precinct', 'office', 'district', 'party',
                    'candidate', 'votes', 'election_day', 'absentee',
                    'early_voting'])
        for r in out_rows:
            w.writerow(r)
    print(f'wrote {len(out_rows)} rows', file=sys.stderr)
    for p in problems:
        print('PROBLEM:', p, file=sys.stderr)
    print(f'{len(problems)} problems', file=sys.stderr)
    print(f'{len(contests_done)} contest instances '
          f'(expected ~40 x precincts)', file=sys.stderr)


if __name__ == '__main__':
    main()
