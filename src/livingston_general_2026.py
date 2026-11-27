#!/usr/bin/env python3
"""Parse Livingston County November 2026 general "Statement of Votes Cast
Unofficial Results Report" (65 consolidated precincts).

Layout: contest-major pages, rotated candidate headers (extracted from
non-upright chars, mirrored), one row per precinct rebuilt from word
coordinates.  Unlike the August primary (rotated_column_sovc_parser), general
candidate headers pair a running mate onto two rotated bands ~9pt apart
('Jocelyn Benson' + 'Winnie Brinks, DEM' -> 'Jocelyn Benson/Winnie Brinks'),
titles tail '- Vote for not more than N', the party column is blank per the
general-file convention (Straight Party candidates keep their printed party
as the candidate name), and there is no separate write-in column (Unresolved
write-in votes only, no Invalid/Rejected).  Each row satisfies

    candidates + Under + Over + Unresolved == Total Ballots Cast
    Early + Absentee + Precinct Ballots Cast == Total Ballots Cast

so Total Ballots Cast is the emitted 'Ballots Cast' pseudo row and the
Early/Absentee/Precinct columns carry the vote-method breakdown the repo
renders as early_voting/absentee/election_day.

Each contest ends with a printed 'Totals' county row used for verification.
"""
import argparse
import collections
import csv
import re
import sys

import pdfplumber

NUM = re.compile(r'^\d[\d,]*$|^[\d.]+%$')
VOTE_FOR = re.compile(r' - Vote for not more than (\d+)$')
DISTRICT_PATTERNS = [
    (re.compile(r'^Representative in Congress (\d+)(?:st|nd|rd|th) District$'),
     'U.S. House'),
    (re.compile(r'^State Senator (\d+)(?:st|nd|rd|th) District$'), 'State Senate'),
    (re.compile(r'^Representative in State Legislature (\d+)(?:st|nd|rd|th) District$'),
     'State House'),
]
PARTY_TAG = re.compile(r', (?:DEM|REP|LIB|UST|GRN|WCP|NLP|NPA)$')
AUX = ('Cast Votes', 'Undervotes', 'Overvotes', 'Unresolved write-in votes',
       'Early Voting Ballots Cast', 'Absentee Voting Ballots Cast',
       'Precinct Voting Ballots Cast', 'Total Ballots Cast',
       'Registered Voters')


def header_cols(page):
    """[(x, text)] rotated column headers, clustered on x0."""
    bands = collections.defaultdict(list)
    for c in page.chars:
        if not c.get('upright'):
            bands[round(c['x0'])].append(c)
    cols = []
    for x in sorted(bands):
        chars = sorted(bands[x], key=lambda c: c['top'])
        cols.append((x, ''.join(c['text'] for c in chars)[::-1]))
    return cols


def page_title(page_text):
    lines = [l.strip() for l in page_text.splitlines()]
    run_date = next((i for i, l in enumerate(lines)
                     if l.startswith('Run Date')), None)
    if run_date is None:
        return None
    nxt = lines[run_date + 1] if run_date + 1 < len(lines) else ''
    if nxt and nxt != 'Precinct':
        return nxt
    for i in range(run_date + 1, len(lines)):
        if lines[i] == 'Precinct':
            return ' '.join(lines[run_date + 1:i])
    return None


def map_office(title):
    title = VOTE_FOR.sub('', title)
    for pat, name in DISTRICT_PATTERNS:
        m = pat.match(title)
        if m:
            return name, m.group(1)
    # Village/local offices print office-first with no separator ('Trustee
    # Village of Fowlerville'); the repo's convention is jurisdiction-first.
    m = re.match(r'(?:Village )?(President|Clerk|Treasurer|Trustee|Supervisor) '
                 r'(Village of [A-Z].+|City of [A-Z].+)$', title)
    if m:
        return f'{m.group(2)} {m.group(1)}', ''
    return title, ''


def candidates_from(cols):
    """Group the rotated columns left of 'Cast Votes' into candidates.

    Running mates occupy two adjacent bands ~9pt apart; solo candidates
    (straight-party, Yes/No) sit ~28-40pt from their neighbours.  The
    emitted name joins mates with the 'A/B' form the other 2026 general
    files use; the ', CODE' party tags drop (general party column is blank).
    """
    cand_x = []
    for x, t in cols:
        if t == 'Cast Votes':
            break
        cand_x.append((x, t))
    cands = []
    i = 0
    while i < len(cand_x):
        x, t = cand_x[i]
        # A mate pair is an untagged name band followed within ~9pt by the
        # mate's tagged band (governor/running mates); solo candidates
        # (state boards, straight party, Yes/No) each carry the 'Name, TAG'
        # on their own band ~36pt apart.
        if i + 1 < len(cand_x) and cand_x[i + 1][0] - x <= 16 \
                and not PARTY_TAG.search(t) \
                and PARTY_TAG.search(cand_x[i + 1][1]):
            b = PARTY_TAG.sub('', cand_x[i + 1][1]).strip()
            cands.append(f'{t.strip()}/{b}')
            i += 2
        else:
            cands.append(PARTY_TAG.sub('', t.strip()))
            i += 1
    return cands


class Contest:
    def __init__(self, title):
        self.title = title
        self.rows = {}        # precinct label -> [candidate..., aux 9]
        self.totals = None
        self.cand_names = []

    def finish(self, county, out_rows, problems):
        office, district = map_office(self.title)
        cand_names = self.cand_names
        n_cand = len(cand_names)
        for precinct in sorted(self.rows):
            cells = self.rows[precinct]
            if len(cells) != n_cand + 9:
                problems.append(f'{precinct} / {self.title}: {len(cells)} '
                                f'cells, expected {n_cand + 9}')
                continue
            ints = [c.replace(',', '') for c in cells]
            cast = int(ints[n_cand])
            under = int(ints[n_cand + 1])
            over = int(ints[n_cand + 2])
            unresolved = int(ints[n_cand + 3])
            early = int(ints[n_cand + 4])
            absentee = int(ints[n_cand + 5])
            election = int(ints[n_cand + 6])
            total = int(ints[n_cand + 7])
            if cast + under + over + unresolved != total:
                # Single-seat contests hold exactly; multi-seat ones
                # approximate votes_cast = vote_for * ballots (the printed
                # Undervotes count omits a few seats), so only they are
                # skipped.
                m = VOTE_FOR.search(self.title)
                vote_for = int(m.group(1)) if m else 1
                if vote_for == 1:
                    problems.append(f'{precinct} / {self.title}: candidates '
                                    f'{cast} + under {under} + over {over} + '
                                    f'unresolved {unresolved} != total '
                                    f'{total}')
            if early + absentee + election != total:
                problems.append(f'{precinct} / {self.title}: early {early} '
                                f'+ absentee {absentee} + precinct '
                                f'{election} != total {total}')

            # The source splits ballots by method per CONTEST, not per
            # candidate, so the breakdown columns ride the Ballots Cast
            # row only (candidate rows carry votes alone).
            def emit(name, votes, breakdown=False):
                b = [election, absentee, early] if breakdown else ['', '', '']
                out_rows.append([county, precinct, office, district, '',
                                 name, votes] + b)
            for name, v in zip(cand_names, ints[:n_cand]):
                emit(name, int(v))
            if unresolved > 0:
                emit('Write-In', unresolved)
            emit('Ballots Cast', total, breakdown=True)
        # Sum the precinct rows against the printed Totals row.
        if self.totals is not None and len(self.totals) == n_cand + 9:
            tt = [t.replace(',', '') for t in self.totals]
            for j, name in enumerate(cand_names):
                summed = sum(int(r[j].replace(',', ''))
                             for r in self.rows.values())
                if summed != int(tt[j]):
                    problems.append(f'{self.title}: Totals {name} '
                                    f'{tt[j]} != precinct sum {summed}')
            summed = sum(int(r[-2].replace(',', ''))
                         for r in self.rows.values())
            if summed != int(tt[n_cand + 7]):
                problems.append(f'{self.title}: Totals Ballots Cast '
                                f'{tt[n_cand + 7]} != precinct sum {summed}')
        for j, col in ((n_cand + 4, 'early_voting'), (n_cand + 5, 'absentee'),
                       (n_cand + 6, 'election_day')):
            summed = sum(int(r[j].replace(',', ''))
                         for r in self.rows.values())
            if summed != int(self.totals[j].replace(',', '')):
                problems.append(f'{self.title}: Totals {col} '
                                f'{self.totals[j]} != precinct sum {summed}')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('pdf')
    ap.add_argument('--county', required=True)
    ap.add_argument('--out', required=True)
    args = ap.parse_args()

    out_rows = []
    problems = []
    contest = None
    with pdfplumber.open(args.pdf) as pdf:
        for page in pdf.pages:
            text = page.extract_text() or ''
            if 'End of report' in text:
                continue
            cols = header_cols(page)
            title = page_title(text)
            if not cols or not title:
                problems.append('page with no column headers or title')
                continue
            if contest is not None and title != contest.title:
                contest.finish(args.county, out_rows, problems)
                contest = None
            if contest is None:
                contest = Contest(title)
            if any(t == 'Cast Votes' for _, t in cols):
                # Wide contests interleave turnout-only continuation pages
                # whose single rotated header ('Turnout Percentage') must
                # not overwrite the candidate list.
                contest.cand_names = candidates_from(cols)
            words = page.extract_words()
            max_x = cols[-1][0] + 20
            numw = [w for w in words if NUM.match(w['text'])
                    and 105 <= w['x0'] <= max_x]
            bands = collections.defaultdict(list)
            for w in numw:
                bands[round(w['top'])].append(w)
            tops = sorted(bands)
            merged = []
            for t in tops:
                if merged and t - merged[-1][-1] <= 2:
                    merged[-1].append(t)
                else:
                    merged.append([t])
            label_words = [w for w in words if w['x1'] < 105]
            prec_top = min((w['top'] for w in words
                            if w['text'] == 'Precinct' and w['x1'] < 105),
                           default=0)
            for group in merged:
                if group[0] < prec_top:
                    continue
                cells = bands[group[0]]
                if len(cells) < 3:
                    continue  # banner noise rows
                top = sum(group) / len(group)
                rowcells = sorted(cells, key=lambda w: w['x0'])
                label = ' '.join(w['text'] for w in sorted(
                    (w for w in label_words if abs(w['top'] - top) <= 8),
                    key=lambda w: (w['top'], w['x0'])))
                values = [w['text'] for w in rowcells
                          if not w['text'].endswith('%')]
                if label.startswith('Totals'):
                    contest.totals = values
                    continue
                if label in contest.rows:
                    problems.append(f'{contest.title}: duplicate precinct '
                                    f'row {label!r}')
                    continue
                contest.rows[label] = values
        if contest is not None:
            contest.finish(args.county, out_rows, problems)

    with open(args.out, 'w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(['county', 'precinct', 'office', 'district', 'party',
                    'candidate', 'votes', 'election_day', 'absentee',
                    'early_voting'])
        for row in out_rows:
            w.writerow(['' if v is None else v for v in row])
    print(f'Wrote {len(out_rows)} rows to {args.out}')
    for p in problems:
        print('PROBLEM:', p, file=sys.stderr)
    print(f'{len(problems)} problems', file=sys.stderr)


if __name__ == '__main__':
    main()
