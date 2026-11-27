#!/usr/bin/env python3
"""Parse Dominion "detail.xlsx" election-result workbooks (Oakland and
Roscommon Nov 2026 general) into openelections per-county precinct CSVs.

Shape: a zip with detail.xlsx, sheets 'Table of Contents' plus one sheet
per contest numbered '1'..'N'.  Each contest sheet is

  row 0: contest title
  row 1: choice names at their block start columns (party-prefixed in
         Roscommon; bare party names are the straight-party choices;
         named write-ins print '(Write-in)', and rejected/unassigned
         write-ins print as their own choices)
  row 2: column labels — Precinct, Registered Voters, then one block of
         method columns (+Total Votes) per choice; Oakland prints one
         trailing 'Total' column after the last block
  rows:  per-precinct values, then a 'Total:' row

Oakland block: Absentee - Local, Election, Absentee - County, Early
Voting - Regional, Early Voting - Central, Total Votes.  Roscommon block:
two merged 'Total Votes' columns (no method detail).

The workbook carries no candidate party tags; candidate party is emitted
blank (CLAUDE.md convention) except straight-party rows, whose party
comes from the choice name.  A 'Registered Voters' pseudo-office row is
emitted per precinct.  Rejected/unassigned write-in choices collapse
into one 'Write-In' row.

Usage:
  python src/dominion_detail_xlsx_parser.py <detail xlsx or zip> <county> <out.csv> [--verify]
"""
import argparse
import csv
import io
import re
import sys
import zipfile

PARTY_2 = {'Democratic Party': 'DEM', 'Republican Party': 'REP',
           'Libertarian Party': 'LIB', 'Green Party': 'GRN',
           'U.S. Taxpayers Party': 'UST', 'Natural Law Party': 'NLP',
           'Working Class Party': 'WCP', 'No Party Affiliation': 'NPA'}

DISTRICT_PATTERNS = [
    (re.compile(r'^Representative in Congress,? (\d+)(?:st|nd|rd|th) District', re.I),
     'U.S. House'),
    (re.compile(r'^State Senator,? (\d+)(?:st|nd|rd|th) District', re.I),
     'State Senate'),
    (re.compile(r'^Representative in State Legislature,? (\d+)(?:st|nd|rd|th) District', re.I),
     'State House'),
]

COUNTY_CONFIG = {
    'Oakland': {
        'methods': {
            'Absentee - Local': 'absentee_local',
            'Absentee - County': 'absentee_county',
            'Election': 'election_day',
            'Early Voting - Regional': 'early_voting_-_regional',
            'Early Voting - Central': 'early_voting_central',
        },
        'breakdown_order': ['absentee_local', 'early_voting_central',
                            'absentee_county', 'early_voting_-_regional',
                            'election_day'],
    },
    'Roscommon': {
        'methods': {},
        'breakdown_order': [],
        'title_map': {},
    },
}

# Roscommon sheet titles print truncated and ALL-CAPS; each contest's
# suffix-stripped title maps to its office (and districts where printed).
ROSACCEPT = 'Roscommon'
COUNTY_CONFIG['Roscommon']['title_map'] = {
    'GOVERNOR AND LIEUTENANT GOVERNOR State': 'Governor',
    'SECRETARY OF STATE State': 'Secretary of State',
    'ATTORNEY GENERAL State': 'Attorney General',
    'United States Senator': 'U.S. Senate',
    'STATE SENATOR State Senate District 36': 'STATE SENATOR State Senate District 36',
    'REPRESENTATIVE IN STATE LEGISLATURE State Representative': 'State House',
    'MEMBER OF THE STATE BOARD OF EDUCATION State': 'State Board of Education',
    'REGENT OF THE UNIVERSITY OF MICHIGAN State':
        'Regent of the University of Michigan',
    'TRUSTEE OF MICHIGAN STATE UNIVERSITY State':
        'Trustee of Michigan State University',
    'GOVERNOR OF WAYNE STATE UNIVERSITY State':
        'Governor of Wayne State University',
    'COUNTY ROAD COMMISSIONER Roscommon County': 'County Road Commissioner',
    'SUPERVISOR Denton Township': 'Denton Township Supervisor',
    'CLERK Backus Township': 'Backus Township Clerk',
    'CLERK Denton Township': 'Denton Township Clerk',
    'CLERK Richfield Township': 'Richfield Township Clerk',
    'TRUSTEE Roscommon Township': 'Roscommon Township Trustee',
    'Constable Higgins Township': 'Higgins Township Constable',
    'JUSTICE OF SUPREME COURT Supreme Court': 'Justice of Supreme Court',
    'JUDGE OF COURT OF APPEALS 4th District': 'Court of Appeals Judge',
    'JUDGE OF DISTRICT COURT 82nd District': 'District Court Judge',
    'COMMUNITY COLLEGE BOARD OF TRUSTEES MEMBER Kirtland Comm':
        'Community College Board of Trustees Member '
        'Kirtland Community College',
    'LOCAL SCHOOL DISTRICT BOARD MEMBER Roscommon Area Public':
        'Local School District Board Member Roscommon Area Public Schools',
    'Local School District Board Member PT Roscommon Area Pub':
        'Local School District Board Member Partial Term '
        'Roscommon Area Public Schools',
    'LOCAL SCHOOL DISTRICT BOARD MEMBER Houghton Lake Communi':
        'Local School District Board Member Houghton Lake Community Schools',
    'PRESIDENT Village of Roscommon': 'Village of Roscommon President',
    'CLERK Village of Roscommon': 'Village of Roscommon Clerk',
    'TREASURER Village of Roscommon': 'Village of Roscommon Treasurer',
    'TRUSTEE Village of Roscommon': 'Village of Roscommon Trustee',
    'Trustee PT Village of Roscommon':
        'Village of Roscommon Trustee Partial Term',
}

HEADER = ['county', 'precinct', 'office', 'district', 'party', 'candidate', 'votes']
WRITE_IN_NAMES = {'unassigned write-ins', 'rejected write-ins', 'write-in'}
NAMED_WRITE_IN = re.compile(r'\s*\((?:Write-in|Write-In)\)\s*$')


def norm(s):
    return ' '.join(str(s or '').split())


def last_votes(tv_candidates, labels, start, end):
    if 'total votes' in [labels[i].lower() for i in tv_candidates]:
        return [i for i in tv_candidates if labels[i].lower() == 'total votes'][-1]
    return tv_candidates[-1]


def map_office(title, config=None):
    config = config or {}
    tm = config.get('title_map', {})
    title = re.sub(r'\s*\((?:Vote For |)\s*\d+\)$', '', title).strip()
    if title in tm:
        title = tm[title]
    for pat, office in DISTRICT_PATTERNS:
        m = pat.match(title)
        if m:
            return office, m.group(1)
    m = re.match(r'Representative in Congress Congressional District (\d+)$',
                 title, re.I)
    if m:
        return 'U.S. House', m.group(1)
    m = re.match(r'State Senator State Senate District (\d+)$', title, re.I)
    if m:
        return 'State Senate', m.group(1)
    t = title.upper()
    if 'GOVERNOR AND LIEUTENANT GOVERNOR' in t:
        return 'Governor', ''
    if t.startswith('UNITED STATES SENATOR'):
        return 'U.S. Senate', ''
    if t.startswith('MEMBER OF THE STATE BOARD OF EDUCATION') or \
            t.startswith('STATE BOARD OF EDUCATION'):
        return 'State Board of Education', ''
    if t.startswith('STRAIGHT PARTY'):
        return 'Straight Party', ''
    # Roscommon keeps 'Prosecuting Attorney' bare (2024/2026 precedent)
    if title in ('Prosecuting Attorney',):
        return title, ''
    return title, ''


def district_of(office, title, config):
    if office in ('Court of Appeals Judge', 'District Court Judge'):
        m = re.search(r'(\d+)', title)
        return m.group(1) if m else ''
    return ''


def read_workbook(path):
    if path.endswith('.zip'):
        with zipfile.ZipFile(path) as a:
            buf = io.BytesIO(a.read('detail.xlsx'))
    else:
        buf = path
    import openpyxl
    wb = openpyxl.load_workbook(buf, read_only=True)
    out = []
    if 'Registered Voters' in wb.sheetnames:
        rows = [[c for c in r]
                for r in wb['Registered Voters'].iter_rows(values_only=True)]
        out.append(('Registered Voters', rows))
    sheets = sorted((n for n in wb.sheetnames if n.isdigit()), key=int)
    for name in sheets:
        rows = [[c for c in r] for r in wb[name].iter_rows(values_only=True)]
        out.append((name, rows))
    return out


def parse_turnout(county, rows, config):
    """The 'Registered Voters' sheet: poll-book RV and Ballots Cast."""
    labels = [norm(c) for c in rows[0]]
    rv_idx = labels.index('Registered Voters')
    bc_label = next((l for l in labels if l.lower().startswith('ballots cast')),
                    None)
    if bc_label is None:
        bc_label = next(l for l in labels if l.lower().startswith('total votes'))
    bc_idx = labels.index(bc_label)
    out_rows = []
    for r in rows[1:]:
        precinct = norm(r[0])
        if not precinct:
            continue
        rv = int(str(r[rv_idx] or 0))
        bc = int(str(r[bc_idx] or 0))
        if rv:
            out_rows.append([county, precinct, 'Registered Voters', '', '', '',
                             rv] + [0] * len(config['breakdown_order']))
        if bc:
            out_rows.append([county, precinct, 'Ballots Cast', '', '', '', bc] +
                            [0] * len(config['breakdown_order']))
    return out_rows


def parse_contest(county, rows, config):
    """Return (rows, problems) for one contest sheet."""
    title = norm(rows[0][0])
    office, district = map_office(title, config)
    if office in ('Court of Appeals Judge', 'District Court Judge'):
        district = next(iter(re.findall(r'(\d+)', title)), '')
    methods = config['methods']
    bd_order = config['breakdown_order']
    labels = [norm(c) for c in rows[2]]

    starts = [i for i, c in enumerate(rows[1]) if norm(c)]
    blocks = []
    for j, start in enumerate(starts):
        end = starts[j + 1] if j + 1 < len(starts) else len(labels)
        # a block ends at its last 'Total Votes' label (any 'Total' column
        # printed after the last block belongs to no choice)
        tv_candidates = [i for i in range(start, end)
                         if labels[i].lower().startswith('total')]
        tv = last_votes(tv_candidates, labels, start, end)
        blocks.append({'start': start, 'end': tv + 1,
                       'name': norm(rows[1][start])})

    emit_rows = []      # per precinct in sheet order
    problems = []
    wi_pending = {}     # precinct -> [votes, {col: v}]
    for r in rows[3:]:
        precinct = norm(r[0])
        if not precinct:
            continue
        if precinct.lower().startswith('total'):
            continue   # 'Total:' aggregate row
        if not any(v not in (None, '') for v in r[1:]):
            continue
        precinct_out = []
        for b in blocks:
            vals = list(r[b['start']:b['end']])
            if all(v in (None, '', 0) for v in vals):
                continue
            block_labels = labels[b['start']:b['end']]
            tv_idx = next(i for i in range(len(block_labels) - 1, -1, -1)
                          if block_labels[i].lower().startswith('total'))
            vote = int(vals[tv_idx] or 0)
            mvals = {}
            for i, lab in enumerate(block_labels):
                col = methods.get(lab)
                if col:
                    mvals[col] = mvals.get(col, 0) + int(vals[i] or 0)
            name = b['name']
            lname = norm(name).lower()
            party = ''
            if lname in WRITE_IN_NAMES:
                cell = wi_pending.setdefault(precinct, [0, {}])
                cell[0] += vote
                for col, v in mvals.items():
                    cell[1][col] = cell[1].get(col, 0) + v
                continue
            m = NAMED_WRITE_IN.search(name)
            if m:
                name = name[:m.start()].rstrip()
            # party-prefixed choice names ('DEM Jocelyn Benson')
            pm = re.match(r'^(DEM|REP|LIB|GRN|UST|NLP|WCP|NL|WC|NPA)\s+(.+)$',
                          name)
            party = ''
            if pm:
                party, name = pm.group(1), pm.group(2)
            if office == 'Straight Party':
                party = PARTY_2.get(name, '') or party
            precinct_out.append([county, precinct, office, district, party,
                                 name, vote] +
                                [mvals.get(c, 0) for c in bd_order])
        emit_rows.extend(precinct_out)
    # merged write-in rows, appended per precinct in sheet order
    out_rows = []
    for row in emit_rows:
        out_rows.append(row)
        wi = wi_pending.pop(row[1], None)
        if wi is not None:
            out_rows.append([county, row[1], office, district, '', 'Write-In',
                             wi[0]] + [wi[1].get(c, 0) for c in bd_order])
    # precincts whose only nonzero block was a write-in choice
    for precinct in sorted(wi_pending):
        wi = wi_pending.pop(precinct)
        out_rows.append([county, precinct, office, district, '', 'Write-In',
                         wi[0]] + [wi[1].get(c, 0) for c in bd_order])
    if wi_pending:
        problems.append(f'{title}: write-in precincts without precinct rows')
    return out_rows, problems


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('path')
    ap.add_argument('county')
    ap.add_argument('out')
    ap.add_argument('--verify', action='store_true')
    args = ap.parse_args()
    config = COUNTY_CONFIG[args.county]
    contests = read_workbook(args.path)
    rows = []
    problems = []
    for name, cs in contests:
        if name == 'Registered Voters':
            rows.extend(parse_turnout(args.county, cs, config))
            continue
        out_rows, probs = parse_contest(args.county, cs, config)
        rows.extend(out_rows)
        problems.extend(probs)
    if problems:
        for p in problems[:30]:
            print(p)
        sys.exit(1)
    header = HEADER + config['breakdown_order']
    with open(args.out, 'w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)
    print(f'wrote {len(rows)} rows to {args.out}')
    if args.verify:
        verify(args.path, args.county)


def verify(path, county):
    """Per-choice precinct sums vs each sheet's 'Total:' row."""
    config = COUNTY_CONFIG[county]
    contests = read_workbook(path)
    problems = []
    # re-derive totals straight from the sheets
    import collections
    for rows in contests:
        title = norm(rows[0][0])
        if title.startswith('Precinct') or not rows or len(rows) < 3:
            continue   # turnout sheet or stub
        labels = [norm(c) for c in rows[2]]
        starts = [i for i, c in enumerate(rows[1]) if norm(c)]
        total_row = None
        for r in rows[3:]:
            if norm(r[0]).lower().startswith('total'):
                total_row = r
                break
        if total_row is None:
            problems.append(f'{title}: no Total: row')
            continue
        for j, start in enumerate(starts):
            end = starts[j + 1] if j + 1 < len(starts) else len(labels)
            block_labels = labels[start:end]
            tv_idx = next(i for i in range(len(block_labels) - 1, -1, -1)
                          if block_labels[i].lower().startswith('total'))
            name = norm(rows[1][start])
            t = int(total_row[start + tv_idx] or 0)
            s = 0
            for r in rows[3:]:
                if norm(r[0]).lower().startswith('total'):
                    break
                v = r[start:end][tv_idx]
                if v not in (None, ''):
                    s += int(v)
            if s != t:
                problems.append(f'{title}: {name} precinct sums {s} '
                                f'!= Total {t}')
    if problems:
        print(f'{len(problems)} PROBLEMS')
        for p in problems[:40]:
            print(' ', p)
        sys.exit(1)
    print('verify OK')


if __name__ == '__main__':
    main()
