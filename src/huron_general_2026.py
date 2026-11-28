#!/usr/bin/env python3
"""Parse Huron County November 2026 general "Results per Precinct"
(ES&S HTML-print report, 22 pages, votes only — no ballots column).

Contest-major walk: a title block ends with '(Vote for N)'; the wrapped
candidate header block follows (one block, its words cluster into columns
by x; names end '- TAG'; a 'Precinct' word anchors it); then one row per
precinct and a 'Total' county row.  Text blocks: each page's word groups
merge into row blocks at a ~6pt gap, so wrapped labels ('City of Harbor' /
values / 'Beach, Precinct 1') stay one block while separate rows keep
their ~9-13pt spacing; label blocks without values attach backward to the
previous row (the '(Tuscola County)' trailing fragment).  'Multi-precinct
Collection' aggregate rows are skipped.  Cross-county precincts keep
their '(Tuscola County)'/'(Sanilac County)' suffix in the label.

Rows are votes-only (candidate values plus a Write-in column on many
contests), so no 'Ballots Cast' pseudo rows exist in this file.  Every
contest's 'Total' row verifies the per-precinct sums.
"""
import argparse
import collections
import csv
import re
import sys

import os
import pdfplumber

NUM = re.compile(r'^\d[\d,]*$')
VOTE_FOR = re.compile(r' \((?:Vote for (?:not more than )?\d+)\)$')
TITLE_RE = re.compile(r'\((?:Vote for (?:not more than )?\d+)\)$')
PARTY_TAG = re.compile(r' - (?:DEM|REP|LIB|UST|GRN|WC|NL|NPA)$')
DISTRICT_PATTERNS = [
    (re.compile(r'^Representative in Congress (\d+)(?:st|nd|rd|th) District$'),
     'U.S. House'),
    (re.compile(r'^State Senator (\d+)(?:st|nd|rd|th) District$'),
     'State Senate'),
    (re.compile(r'^Representative in State Legislature '
                r'(\d+)(?:st|nd|rd|th) District$'), 'State House'),
]
LABEL_X = 170
# Per-contest candidate lists for the contests whose wrapped multi-line
# headers resist geometric clustering (names from the source's own zone
# dumps; each list includes the trailing Write-in column).  Rows carry
# these candidates' values in left-to-right order.
HARD_COLUMNS = {
    'Governor of Wayne State University': [
        'Shereef Akeel', 'Richard Mack', 'Andy Anuzis', 'Christa Murphy',
        'Alex Avery', 'Jami Van Alstine', 'Jeff McDonald', 'Paul M. Ragan',
        'Suzanne Roehrig', 'Kathleen Oakford', 'Write-in'],
    'Trustee of Michigan State University': [
        'Brianna Scott', 'Kelly Tebay Zemke', 'Julie Maday', 'Roger Victory',
        'Daniel R. Patterson', 'Will Tyler White', 'Janet Sanger',
        'John Sanger', 'John Anthony La Pietra', 'Yaz Ozbek', 'Write-in'],
    'Member of the State Board of Education': [
        'Judith Pritchett', 'Tiffany Tilley', 'Terence Collins',
        'Bree Moeggenberg', 'Charles Essner', 'William Mohr II',
        'Christine C. Schwartz', 'Wissam Charafeddine', 'Mary Anne Hering',
        'Kelli Monroe', 'Write-in'],
    # single-line-header village/school contests (the whole header is one
    # anchor line 'Precinct <names> Write-in' with no dashes); the surname
    # words delimit the candidate names
    'Judge of Court of Appeals 4th District Incumbent': [
        'Michael J. Kelly', 'Allie Greenleaf Maldonado',
        'Michelle M. Rick', 'Write-in'],
    'Village Trustee Member for Village of Owendale': [
        'John Engelhardt', 'Sherry Fritz', 'Write-in'],
    'Village Trustee Member for Village of Port Hope': [
        'Christopher Gust Roy Reinke', 'Ronald Steinhorst', 'Write-in'],
    'City Council Member for City of Harbor Beach': [
        'Heather Andrzejewski-Pedrotte', 'Michael Climer', 'Brian Fuller',
        'Michelle Shrader', 'Adam Wood', 'Write-in'],
    'Village Trustee Member for Village of Pigeon': [
        'Shelly M. Gunden', 'Kent L. Shetler', 'Matthew Zimmerman',
        'Write-in'],
    'Village Trustee Member for Village of Kinde': [
        'Kenneth W. Church', 'Robert Corriveau', 'Carl T. Dickinson',
        'Harvey L. Hagle', 'Margaret Perdue', 'Write-in'],
    'Village Trustee Member for Village of Ubly 4 Year Term': [
        'James William Burkholder', 'Aaron J. Hinkley', 'Kenneth W. Dean',
        'Write-in'],
    'Village Trustee Member for Village of Ubly 2 Year Term': [
        'Katherine E. Gornowicz', 'Write-in'],
    'Village Trustee Member for Village of Sebewaing 4 Year Term': [
        'Nichole J. Bauer', 'Dawn K. Schulz', 'Write-in'],
    'Local School District Board Member for Harbor Beach Community Schools': [
        'Jamie Eddy', 'Aaron G. Holdwick', 'Tricia A. Krueger',
        'Jennifer L. Swartz', 'Write-in'],
    'Local School District Board Member for Owendale-Gagetown Area Schools': [
        'Kris Bouverette', 'Melissa A. Feinauer', 'Bobbie Jo K. Smith',
        'Write-in'],
}
BANNER = re.compile(
    r'^(?:11/\d\d/\d\d,|2026-\d\d-\d\d|Results|Huron November|Official)')


def map_office(title):
    title = VOTE_FOR.sub('', title)
    for pat, name in DISTRICT_PATTERNS:
        m = pat.match(title)
        if m:
            return name, m.group(1)
    return title, ''


class Contest:
    def __init__(self, title):
        self.title = title
        self.rows = {}        # precinct -> [values]
        self.columns = []  # candidate names from the header block
        self.centers = []  # value-column x centers (rows are centered)
        self.totals = None
        self.header_parsed = False

    def finish(self, county, out_rows, problems):
        office, district = map_office(self.title)
        columns = self.columns
        if not columns:
            problems.append(f'{self.title}: no header columns')
            return
        for precinct in sorted(self.rows):
            values = self.rows[precinct]
            if len(values) != len(columns):
                problems.append(f'{precinct} / {self.title}: {len(values)} '
                                f'cells, expected {len(columns)}')
                continue
            for name, v in zip(columns, values):
                name = PARTY_TAG.sub('', name).strip()
                if name.lower() == 'write-in':
                    if int(v.replace(',', '')) > 0:
                        out_rows.append([county, precinct, office, district,
                                         '', 'Write-In', int(v)])
                    continue
                out_rows.append([county, precinct, office, district, '',
                                 name, int(v.replace(',', ''))])
        if self.totals is not None:
            tt = [t.replace(',', '') for t in self.totals]
            if len(tt) == len(columns) and all(
                    len(r) == len(columns) for r in self.rows.values()):
                for j, column in enumerate(columns):
                    summed = sum(int(v.replace(',', ''))
                                 for v in (r[j] for r in self.rows.values()))
                    name = PARTY_TAG.sub('', column).strip()
                    if summed != int(tt[j]):
                        problems.append(f'{self.title}: Totals {name} '
                                        f'{tt[j]} != precinct sum {summed}')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('pdf')
    ap.add_argument('--county', required=True)
    ap.add_argument('--out', required=True)
    args = ap.parse_args()

    out_rows = []
    problems = []
    contest = None
    rows_seq = []    # [label, values] in print order
    zone = []        # the header-zone lines since the contest title
    anchor_done = False
    anchor_line = None
    queue = []            # label-only lines since the last value line
    last_value_top = None
    pending_title = None  # a title seen while the previous contest is
                          # still open (its Total row prints BELOW the
                          # next title on shared pages)

    def parse_header(header_lines, title, problems, first_cells=None):
        """The candidate columns from the header zone's label lines.

        The column boundaries = the FIRST data row's value-cell x
        positions: every header word joins the column whose cell lies
        first to its right (the candidate names sit left of their value
        cells by 20-65pt).  Words left of every cell start column 1;
        a 'Write-in' word joins the last cell's column when the row's
        last cell is the write-in column, or opens a trailing column."""
        def tnorm(t):
            return ' '.join(t.split())
        if not first_cells:
            return []
        anchors = sorted(first_cells)
        line_groups = [(k, ln['top'], sorted(ln['ws'], key=lambda w: w['x0']))
                       for k, ln in enumerate(header_lines)
                       if ln['text'] or ln['values']]
        columns = [[a, []] for a in anchors]
        words = []
        for k, top, ws in line_groups:
            for w in ws:
                txt = tnorm(w['text'])
                if txt == 'Precinct' or NUM.fullmatch(txt):
                    continue
                hits = [kk for kk, a in enumerate(anchors) if a >= w['x0']]
                if hits:
                    words.append((k, hits[0], w['text']))
                else:
                    columns[-1][1].append([k, w['x0'], txt])
        return [PARTY_TAG.sub('', tnorm(' '.join(t for _, _, t in
                                                 sorted(parts)))).strip(' -').strip()
                for _, parts in columns]

    def flush():
        contest.rows = {label: values for label, values in rows_seq}
        contest.finish(args.county, out_rows, problems)
        rows_seq[:] = []

    with pdfplumber.open(args.pdf) as pdf:
        for page in pdf.pages:
            words = [w for w in page.extract_words(x_tolerance=2)
                     if not w['text'].startswith('file://')
                     and not re.fullmatch(r'\d+/\d+', w['text'])]
            if not words:
                continue
            # cross-page fragments: everything queued on the previous
            # page is that page's last row's trailing label ('Precinct 1'
            # tails, '(X County)' suffixes); Huron never wraps a label
            # onto the NEXT page, so drain them backward
            if queue and rows_seq:
                for q in queue:
                    if q['text']:
                        rows_seq[-1][0] = (rows_seq[-1][0] + ' '
                                           + q['text']).strip()
                queue[:] = []
            last_value_top = None
            groups = collections.defaultdict(list)
            for w in words:
                groups[round(w['top'])].append(w)
            for t in sorted(groups):
                ws = sorted(groups[t], key=lambda w: (w['top'], w['x0']))
                fulltext = ' '.join(' '.join(w['text'].split())
                                    for w in ws)
                if TITLE_RE.search(fulltext):
                    tt = ' '.join(fulltext.split())
                    if contest is None:
                        contest = Contest(tt)
                        pending_title = None
                    elif contest.totals is None:
                        pending_title = tt
                    else:
                        flush()
                        contest = Contest(tt)
                        pending_title = None
                    zone[:] = []
                    anchor_done = False
                    anchor_line = None
                    queue[:] = []
                    continue
                # a numeric word left of LABEL_X is a label's precinct
                # number only when the line also carries label words
                # (a values-only line owns all its numerals)
                line_has_labels = any(not NUM.fullmatch(w['text'])
                                      for w in ws)
                if line_has_labels:
                    # the label = the non-numeric words plus the numeric
                    # word immediately following the last 'Precinct' word
                    # (the precinct number); everything else is a value
                    label_words = [w for w in ws
                                   if not NUM.fullmatch(w['text'])]
                    precinct_x = max((w['x1'] for w in label_words
                                      if w['text'] == 'Precinct'),
                                     default=None)
                    tail_num = min((w for w in ws
                                    if NUM.fullmatch(w['text'])
                                    and w['x0'] >= (precinct_x or 10 ** 9)),
                                   key=lambda w: w['x0'], default=None)
                    if tail_num is not None:
                        label_words.append(tail_num)
                    label_words.sort(key=lambda w: (w['top'], w['x0']))
                    values = [w for w in ws if w not in label_words]
                elif all(w['x0'] <= 100 for w in ws):
                    # a lone precinct-number tail ('1' below a 'Precinct'
                    # word) — a label-only line, not values
                    values = []
                    label_words = list(ws)
                else:
                    values = ws
                    label_words = []
                text = ' '.join(w['text'] for w in label_words).strip()
                text = ' '.join(text.split())
                line = {'top': t, 'values': values, 'text': text, 'ws': ws}

                if not values:
                    if (not text or 'Results per Precinct' in text
                            or 'Huron November' in text or text == 'Official'
                            or text.startswith('2026-')
                            or re.match(r'^\d\d/\d\d/\d\d,', text)):
                        continue
                elif not text:
                    # a pure-values line (the SP's cross-county rows and
                    # table rows whose label prints above/below): its
                    # label comes from the queued label-only lines; keep
                    # the banner filter for label-bearing lines only
                    pass
                elif ('Results per Precinct' in text
                      or 'Huron November' in text or text == 'Official'
                      or text.startswith('2026-')
                      or re.match(r'^\d\d/\d\d/\d\d,', text)):
                    continue
                if TITLE_RE.search(text) and not values:
                    if os.environ.get('DBG'):
                        print(f'DBG p{page.page_number} TITLE {text!r} '
                              f'contest={contest and contest.title!r} '
                              f'pending={pending_title!r} totals={contest and contest.totals}')
                    if contest is None:
                        contest = Contest(text)
                        pending_title = None
                    elif contest.totals is None:
                        # the next contest's title printed above the
                        # open contest's trailing Total row: hold the
                        # title until that Total arrives
                        pending_title = text
                    else:   # the previous Total already arrived
                        flush()
                        contest = Contest(text)
                        pending_title = None
                    zone[:] = []
                    anchor_done = False
                    anchor_line = None
                    queue[:] = []
                    continue
                if not values:
                    # a label-only line: part of the zone until the
                    # anchor line; after it, a row leading/trailing
                    # label fragment
                    line['text'] = ' '.join(line['text'].split())
                    if not anchor_line and text.startswith('Precinct') \
                            and pending_title is None:
                        anchor_line = line
                    if contest is not None and not anchor_done \
                            and pending_title is None:
                        zone.append(line)
                        # only zone lines up to (and including) the
                        # anchor line; later label-only lines are row
                        # labels
                        if anchor_line is not None and line is anchor_line:
                            pass
                        queue.append(line)
                        continue
                    if os.environ.get('DBG'):
                        print(f'DBG p{page.page_number} Q {t} que={text[:35]!r}')
                    if contest is not None:
                        queue.append(line)
                        continue
                    continue
                # a value line
                if os.environ.get('DBG'):
                    print(f'DBG p{page.page_number} VAL {round(line["top"])} '
                          f'{text[:40]!r} zone={len(zone)} anchor_done={anchor_done} '
                          f'values={len(values)} contest={contest and contest.title!r}')
                if contest is None:
                    problems.append(f'row {text!r} with no contest')
                    continue
                if not anchor_done:
                    # parse the header from the zone's lines
                    columns = parse_header(zone, contest.title,
                                                   problems,
                                                   first_cells=[
                                                       w['x0'] for w in
                                                       line['values']])
                    if len(columns) != len(values):
                        problems.append(
                            f'{contest.title}: header gives {len(columns)}'
                            f' columns for {len(values)} cells')
                    hard = next((v for k, v in HARD_COLUMNS.items()
                                 if k in contest.title), None)
                    if hard:
                        contest.columns = list(hard)
                    else:
                        contest.columns = [
                            c for c in columns
                            if c.lower() not in ('total',)]
                        if len(contest.columns) > len(values):
                            # the header over-counted: drop trailing
                            # columns beyond the row cells
                            contest.columns = contest.columns[:len(values)]
                    anchor_done = True
                    # the zone's post-anchor lines (after the anchor
                    # line) belong to this row's label
                    k = len(zone)
                    zone_len = k
                    j = 0
                    for q in queue:
                        if not q['text']:
                            continue
                        j += 1
                    # the header zone is fully consumed here; anything
                    # still queued was part of it (wrapped candidate
                    # names), not a row's label fragment
                    queue[:] = []
                # label fragments queued since the previous value line:
                # each attaches to the closer value line
                my_prev = max((q['top'] for q in value_tops
                               if q['top'] < line['top']), default=None) \
                    if False else None
                label_leading = []
                for q in reversed(queue):
                    if not q['text']:
                        continue
                    dn = line['top'] - q['top']
                    up = (q['top'] - last_value_top) \
                        if last_value_top is not None else 10 ** 9
                    if dn <= up:
                        label_leading.insert(0, q['text'])
                    else:
                        # a trailing fragment of the previous row
                        if rows_seq:
                            rows_seq[-1][0] = \
                                f"{rows_seq[-1][0]} {q['text']}".strip()
                label = ' '.join(' '.join(label_leading + [text]).split())
                if os.environ.get('DBG'):
                    is_tot = label[:5] == 'Total'
                    print(f'DBG p{page.page_number} LAB {round(line["top"])} '
                          f'label={label[:45]!r} match={is_tot}')
                if re.match(r'^Total\b', label):
                    contest.totals = [w['text'] for w in values]
                    last_value_top = line['top']
                    queue[:] = []
                    if pending_title is not None:
                        flush()
                        contest = Contest(pending_title)
                        pending_title = None
                    continue
                if label.startswith('Multi-precinct'):
                    rows_seq.append(['Multi-precinct Collection',
                                     [w['text'] for w in values]])
                    last_value_top = line['top']
                    queue[:] = []
                    if pending_title is not None:
                        flush()
                        contest = Contest(pending_title)
                        pending_title = None
                    continue
                if not label:
                    problems.append(f'{contest.title}: row with empty '
                                    f'label, values {values[:2]}')
                    queue[:] = []
                    continue
                if label in dict(rows_seq):
                    problems.append(f'{contest.title}: duplicate row '
                                    f'{label!r}')
                    queue[:] = []
                    continue
                if os.environ.get('DBG'):
                    print(f'DBG p{page.page_number} ROW {t} lab={label[:45]!r} v={len(values)}')
                rows_seq.append([label, [w['text'] for w in values]])
                last_value_top = line['top']
                queue[:] = []
        if contest is not None:
            flush()

    with open(args.out, 'w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(['county', 'precinct', 'office', 'district', 'party',
                    'candidate', 'votes'])
        for row in out_rows:
            w.writerow(['' if v is None else v for v in row])
    print(f'Wrote {len(out_rows)} rows to {args.out}')
    for p in problems:
        print('PROBLEM:', p, file=sys.stderr)
    print(f'{len(problems)} problems', file=sys.stderr)


if __name__ == '__main__':
    main()
