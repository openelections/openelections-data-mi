#!/usr/bin/env python3
"""Parse Crawford County November 2026 general precinct data from the nine
per-township ES&S "Election Summary Report" PDFs (one per township / city,
8-9 pages each, 2-3 contests per page).

Each contest follows a strict rhythm, so the parser is expectation-driven:

    <title line(s) — may wrap, anchored by the bare 'Total' line>
    Total
    Times Cast N / R P%
    Candidate Party Total
    <candidate rows>
    Total Votes N
    Total
    [<name> WRITE-IN <n>]         # qualified write-in listings
    Unresolved Write-In N

Candidate rows come in three shapes: 'Name PARTY n'; a wrapped row whose
name prints first, the party/votes second and (for mates) the tail after
('Jocelyn Benson/Winnie' / 'DEM 379' / 'Brinks'); and party-less
nonpartisan rows 'Name n'.  Proposals print 'Yes n' / 'No n'.  The
contest's 'Times Cast' is the precinct's Ballots Cast (identical for
every contest on the page) and emits once per precinct; 'Unresolved
Write-In' > 0 emits a Write-In row.  Every contest verifies its candidate
sum against the printed 'Total Votes'.
"""
import argparse
import csv
import glob
import re
import sys

import pdfplumber

NUM = re.compile(r'^\d[\d,]*$')
VOTE_TAIL = re.compile(r'\(Vote for (?:not more than )?(\d+)\)$')
ROW = re.compile(r'^(.+?) (DEM|REP|LIB|UST|GRN|WC|NL|NPA) (\d[\d,]*)$')
PARTYVOTES = re.compile(r'^(DEM|REP|LIB|UST|GRN|WC|NL|NPA) (\d[\d,]*)$')
NAMEVOTES = re.compile(r'^(.+?) (\d[\d,]*)$')
YESNO = re.compile(r'^(Yes|No) (\d[\d,]*)$')
WRITEIN = re.compile(r'^(.+?) WRITE-IN (\d[\d,]*)$')
TOTALV = re.compile(r'^Total Votes (\d[\d,]*)$')
UNRES = re.compile(r'^Unresolved Write-In (\d[\d,]*)$')
TIMES = re.compile(r'^Times Cast (\d[\d,]*) / \d[\d,]* \d+\.\d+%$')
DISTRICT_PATTERNS = [
    (re.compile(r'^Representative in Congress (\d+)(?:st|nd|rd|th) District$'),
     'U.S. House'),
    (re.compile(r'^State Senator (\d+)(?:st|nd|rd|th) District$'),
     'State Senate'),
    (re.compile(r'^Representative in State Legislature '
                r'(\d+)(?:st|nd|rd|th) District$'), 'State House'),
]
SUMMARY_FOR = re.compile(
    r'Summary for: All Contests, (.+?), Precinct (\d+)')
OFFICE_RENAMES = {
    'Governor and Lieutenant Governor': 'Governor',
    'United States Senator': 'U.S. Senate',
    'Member of the State Board of Education': 'State Board of Education',
    'Straight Party Ticket': 'Straight Party',
}
SP_PARTIES = {
    'Democratic Party': 'DEM', 'Republican Party': 'REP',
    'Libertarian Party': 'LIB', 'U.S. Taxpayers Party': 'UST',
    'Green Party': 'GRN', 'Working Class Party': 'WC',
    'Natural Law Party': 'NL',
}
BOILER = ('Election Summary Report', 'General Election',
          'Crawford County, Michigan', 'Crawford County Michigan')
DATE = re.compile(r'^November \d\d, 2026$')
PAGEHDR = re.compile(r'^Page: \d+ of \d+')


def map_office(title):
    t = VOTE_TAIL.sub('', title).strip()
    t = ' '.join(t.split())
    for pat, name in DISTRICT_PATTERNS:
        m = pat.match(t)
        if m:
            return name, m.group(1)
    return OFFICE_RENAMES.get(t, t), ''


class Contest:
    def __init__(self, title, precinct, county):
        self.title = title
        self.precinct = precinct
        self.county = county
        self.rows = []          # [name, party, votes]
        self.writeins = []      # qualified write-in listings
        self.total_votes = None
        self.unresolved = None
        self.sp = title == 'Straight Party Ticket'

    def finish(self, out_rows, problems, where):
        office, district = map_office(self.title)
        summed = sum(v for _, _, v in self.rows)
        if self.total_votes is not None and summed != self.total_votes:
            problems.append(f'{self.precinct} / {office}: candidate sum '
                            f'{summed} != Total Votes {self.total_votes}')
        for name, party, votes in self.rows:
            if self.sp:
                party = SP_PARTIES.get(name, party)
            out_rows.append([self.county, self.precinct, office, district,
                             party, name, votes])
        for name, votes in self.writeins:
            out_rows.append([self.county, self.precinct, office, district,
                             '', name, votes])
        if self.unresolved:
            out_rows.append([self.county, self.precinct, office, district,
                             '', 'Write-In', self.unresolved])


def parse_pdf(path, county, out_rows, problems):
    where = path.rsplit('/', 1)[-1]
    p = pdfplumber.open(path)
    precinct = None
    bc_done = set()
    contest = None

    # expectation states
    TITLE, TIMES_, ROWS, TAIL = 'title', 'times', 'rows', 'tail'
    state = TITLE
    title_buf = []
    name_q = []       # wrapped name-part lines pending a party/votes line
    tail_pending = None   # candidate awaiting wrapped-name tail lines

    def start_contest(buf):
        nonlocal state, title_buf, name_q, tail_pending, contest
        title = ' '.join(buf)
        contest = Contest(title, precinct, county)
        state, title_buf, name_q, tail_pending = TIMES_, [], [], None

    for page in p.pages:
        t = page.extract_text(x_tolerance=2) or ''
        lines = [l for l in (' '.join(x.split()) for x in t.splitlines())
                 if l]
        lines = [l for l in lines if l != 'Groups']
        m_sf = next((m for l in lines
                     if (m := SUMMARY_FOR.search(l))), None)
        if m_sf:
            precinct = f'{m_sf.group(1)}, Precinct {m_sf.group(2)}'
        for raw in lines:
            line = raw
            if PAGEHDR.match(line) or DATE.match(line) \
                    or line.startswith(BOILER) \
                    or line.startswith('Summary for:') \
                    or 'Voters Cast:' in line \
                    or line.startswith(('Tabulators', 'All Counting',
                                        'Counting')):
                continue
            m = TIMES.match(line)
            if m:
                bc = int(m.group(1).replace(',', ''))
                if precinct not in bc_done:
                    bc_done.add(precinct)
                    out_rows.append([county, precinct, 'Ballots Cast', '',
                                     '', '', bc])
                continue
            if state == TITLE:
                if line.startswith('Groups '):
                    line = line[len('Groups '):]   # 'Summary for:' wrap tail
                if line == 'Total':
                    start_contest(title_buf)
                    continue
                title_buf.append(line)
                continue
            if state == TIMES_:
                if line == 'Total':
                    continue
                if line == 'Candidate Party Total':
                    state = ROWS
                    continue
                # a long title may wrap past the 'Total' anchor — let
                # title-like lines keep accumulating onto the title
                contest.title = f'{contest.title} {line}'
                continue
            if state == ROWS or state == TAIL:
                if line == 'Total':
                    continue
                m = TOTALV.match(line)
                if m:
                    contest.total_votes = int(m.group(1).replace(',', ''))
                    state = TAIL
                    continue
                m = UNRES.match(line)
                if m:
                    contest.unresolved = int(m.group(1).replace(',', ''))
                    contest.finish(out_rows, problems, path)
                    contest = None
                    state = TITLE
                    continue
                m = WRITEIN.match(line)
                if m:
                    contest.writeins.append(
                        [m.group(1), int(m.group(2).replace(',', ''))])
                    name_q, tail_pending = [], None
                    continue
                m = PARTYVOTES.match(line)
                if m:
                    name = ' '.join(name_q)
                    if tail_pending is not None:
                        problems.append(
                            f'{where}: party/votes line after tail '
                            f'{tail_pending!r}: {line!r}')
                    if not name_q:
                        problems.append(f'{where}: party/votes line with no '
                                        f'name part: {line!r}')
                    name = ' '.join(name_q)
                    contest.rows.append([name, m.group(1),
                                         int(m.group(2).replace(',', ''))])
                    tail_pending = name
                    name_q = []
                    continue
                m = ROW.match(line)
                if m:
                    if tail_pending is not None or name_q:
                        problems.append(
                            f'{where}: full row follows pending wrap '
                            f'{(name_q or [tail_pending])!r}: {line!r}')
                    contest.rows.append([m.group(1), m.group(2),
                                         int(m.group(3).replace(',', ''))])
                    tail_pending, name_q = None, []
                    continue
                m = YESNO.match(line)
                if m:
                    contest.rows.append([m.group(1), '',
                                         int(m.group(2).replace(',', ''))])
                    tail_pending, name_q = None, []
                    continue
                m = NAMEVOTES.match(line)
                if m and not line.startswith('Total'):
                    # nonpartisan candidate row
                    if tail_pending is not None or name_q:
                        problems.append(
                            f'{where}: votes row follows pending wrap '
                            f'{(name_q or [tail_pending])!r}: {line!r}')
                    contest.rows.append([m.group(1), '',
                                         int(m.group(2).replace(',', ''))])
                    tail_pending, name_q = None, []
                    continue
                if re.match(r'^[A-Z][A-Za-z]', line) and ',' not in line \
                        and NUM.match(line.split()[-1]) is None:
                    # wrapped name-part line
                    if tail_pending is not None:
                        # the (single) mate tail merges into the previous
                        # candidate; later alpha lines start the next one
                        prev = contest.rows[-1]
                        prev[0] = f'{prev[0]} {line}'.strip()
                        tail_pending = None
                        name_q = []
                    else:
                        name_q.append(line)
                    continue
                problems.append(f'{where}: unrecognized row line {line!r}')
                continue
            problems.append(f'{where}: unrecognized {state} line {line!r}')
    if state != TITLE and contest is not None:
        contest.finish(out_rows, problems, path)
        problems.append(f'{where}: file ended mid-contest {contest.title!r}')
    p.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--county', default='Crawford')
    ap.add_argument('--out', required=True)
    args = ap.parse_args()

    out_rows = []
    problems = []
    n_pdfs = 0
    for f in sorted(glob.glob('/Users/dwillis/code/openelections-sources-mi/'
                              '2026/general/Crawford*Precinct Summary*.pdf')):
        parse_pdf(f, args.county, out_rows, problems)
        n_pdfs += 1

    with open(args.out, 'w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(['county', 'precinct', 'office', 'district', 'party',
                    'candidate', 'votes'])
        for row in out_rows:
            w.writerow(['' if v is None else v for v in row])
    print(f'{n_pdfs} PDFs; wrote {len(out_rows)} rows to {args.out}')
    for pr in problems:
        print('PROBLEM:', pr, file=sys.stderr)
    print(f'{len(problems)} problems', file=sys.stderr)


if __name__ == '__main__':
    main()
