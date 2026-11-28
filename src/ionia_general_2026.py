#!/usr/bin/env python3
"""Parse Ionia County November 2026 general "OFFICIAL ELECTION RESULTS"
(clerk's office, 20261103 State General Official Results).

Contest-major pages with 90-degree-rotated candidate headers (extracted
from non-upright chars, mirrored — the Livingston-general family), one row
per precinct.  A contest's rows flow over 2-4 pages in two page shapes:

- candidate pages: [candidates..., Cast Votes, Undervotes, Overvotes,
  Rejected write-in votes, Unresolved write-in votes] (optionally followed
  by the method columns on narrow contests); the last one ends with a
  'Totals' county row.
- method pages: [Early Voting Ballots Cast, 'Election Day / Absentee
  Ballots Cast' (one combined column — its header wraps onto a second
  band ~9pt right), Total Ballots Cast, Registered Voters] listing a
  SLICE of the precincts each; a contest can print several method pages
  (the Governor contest has two), each possibly ending with a method
  'Totals' row.

Column assignment is geometric: every page's rotated bands (in x order)
define the column roles, and each row's numeric cells (extracted at
x_tolerance 1.5 so a value cell never fuses with the Turnout percentage)
assign positionally to the bands — so pages that drop the Registered
Voters / Turnout bands still align.  Running mates occupy an untagged band
plus a tagged band ~9pt apart and emit 'A/B' (2026-general convention);
solo candidates carry their own ', TAG'.

Each precinct satisfies

    Cast + Under + Over + Rejected + Unresolved == Total Ballots Cast
    Early + (Election Day / Absentee combined) == Total Ballots Cast

(single-seat contests only; multi-seat ones approximate it the way the
Livingston report does, seats x ballots).  Total Ballots Cast is the
emitted 'Ballots Cast' row and Early + combined ride it as early_voting /
election_day (the source does not split Election Day from Absentee;
'absentee' stays blank).  The Unresolved write-in count emits as a
'Write-In' row.  Every contest's per-precinct sums verify against its
'Totals' row (candidates; and the method columns against the summed
per-precinct method rows).
"""
import argparse
import collections
import csv
import re
import sys

import pdfplumber

NUM = re.compile(r'^-?\d[\d,]*$')
VOTE_FOR = re.compile(r' - Vote for not more than (\d+)$')
DISTRICT_PATTERNS = [
    (re.compile(r'^Representative in Congress (\d+)(?:st|nd|rd|th) District$'),
     'U.S. House'),
    (re.compile(r'^State Senator (\d+)(?:st|nd|rd|th) District$'), 'State Senate'),
    (re.compile(r'^Representative in State Legislature (\d+)(?:st|nd|rd|th) District$'),
     'State House'),
]
PARTY_TAG = re.compile(r', (?:DEM|REP|LIB|UST|GRN|WCP|NLP|NPA)$')
AUX_FRAGMENTS = ('ballots cast', 'cast votes', 'undervotes', 'overvotes',
                 'unresolved write-in votes', 'rejected write-in votes',
                 'registered voters', 'turnout')
CAND_AUX = ('cast votes', 'undervotes', 'overvotes',
            'rejected write-in votes', 'unresolved write-in votes')
AUX5_KEY = ('Cast Votes', 'Undervotes', 'Overvotes', 'Rejected',
            'Unresolved')


def header_bands(page):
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


def classify(bands):
    """Split bands into (candidates, aux bands).

    An aux band continues the previous aux band when it sits ~9pt right
    ('Election Day / Absentee' + 'Ballots Cast'); candidate mate pairs
    share the 9pt spacing but the previous band there is a name.
    """
    cands = []
    aux = []   # [(x, name)]
    prev_aux_x = None
    for x, t in bands:
        low = ' '.join(t.split()).lower()
        if any(frag in low for frag in AUX_FRAGMENTS):
            if aux and prev_aux_x is not None and x - prev_aux_x <= 16:
                aux[-1] = (aux[-1][0], f'{aux[-1][1]} {t.strip()}')
            else:
                aux.append((x, t.strip()))
            prev_aux_x = aux[-1][0]
            continue
        prev_aux_x = None
        cands.append((x, t))
    return cands, aux


def pairs_to_candidates(cand_x):
    """Group candidate bands into candidate names (mate pairs 9pt apart)."""
    cands = []
    i = 0
    while i < len(cand_x):
        x, t = cand_x[i]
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


def aux_roles(aux_names):
    """Per-aux-name role: the 'Cast Votes'..'Unresolved' five drive the
    row checks; the rest (ballots-cast / registered / turnout) are the
    method columns; the Turnout band itself carries no numeric cell."""
    roles = []
    for n in aux_names:
        low = n.lower()
        if 'turnout' in low:
            roles.append('turnout')
        elif 'ballots cast' in low or 'registered' in low:
            roles.append('method')
        else:
            roles.append('aux')
    return roles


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
    return title, ''


class Contest:
    def __init__(self, title):
        self.title = title
        self.rows = {}       # precinct -> {candidate/aux name: value}
        self.method = {}     # precinct -> {method name: value}
        self.totals = {}     # band name -> value (candidate/aux pages)
        self.method_totals = {}   # band name -> value (method pages)
        self.cand_names = []
        self.seat_check = True

    def finish(self, county, out_rows, problems):
        office, district = map_office(self.title)
        cand_names = self.cand_names
        m = VOTE_FOR.search(self.title)
        vote_for = int(m.group(1)) if m else 1
        for precinct in sorted(set(self.rows) | set(self.method)):
            cells = self.rows.get(precinct)
            # Narrow contests carry the method cells on the row dict
            # itself; wide ones spill them to a method page.
            meth = self.method.get(precinct) or {
                k: v for k, v in (cells or {}).items()
                if 'ballots cast' in k.lower() or 'registered' in k.lower()}
            if cells is None:
                problems.append(f'{self.title} / {precinct}: no candidate '
                                f'row (method page only)')
                continue
            if meth is None:
                problems.append(f'{self.title} / {precinct}: no method row')
                continue

            def num(d, name):
                for k, v in (d or {}).items():
                    if name in k.lower():
                        return int(str(v).replace(',', ''))
                return None

            cast = num(cells, 'cast votes')
            under = num(cells, 'undervotes') or 0
            over = num(cells, 'overvotes') or 0
            rejected = num(cells, 'rejected') or 0
            unresolved = num(cells, 'unresolved') or 0
            early = num(meth, 'early voting')
            # Ionia/Ottawa print 'Election Day Ballots Cast'; Montcalm's
            # Dominion canvass names the same column 'Precinct Ballots
            # Cast'
            combined = num(meth, 'election day')
            if combined is None:
                combined = num(meth, 'precinct ballots cast')
            absentee = num(meth, 'absentee') if METHODS3 else 0
            total = num(meth, 'total ballots cast')
            if cast is None or total is None:
                problems.append(f'{self.title} / {precinct}: cells {cells} '
                                f'/ {meth}')
                continue
            if METHODS3:
                if None in (early, combined, absentee):
                    early = combined = absentee = 0
            elif early is None or combined is None:
                early = combined = 0
            seats_sum = cast + under + over + rejected + unresolved
            # total==0 rows are real (a school-district precinct slice
            # with registered voters but no ballots casts all-zeros)
            near_multiple = (total is not None and seats_sum == 0 and
                             total == 0) or any(
                abs(seats_sum - k * total) <= 2 for k in (1, 2, 3, 4))
            if self.seat_check and vote_for == 1 and not near_multiple:
                # Single-seat rows hold exactly (MSU's 'Trustee' titled
                # 'Vote for 1' holds at 2 x Total Ballots Cast, its
                # Undervotes missing a seat or two); multi-seat contests'
                # Undervotes count omits votes the source doesn't explain,
                # so their rows are checked only through the Totals row.
                problems.append(f'{self.title} / {precinct}: cast {cast} + '
                                f'under {under} + over {over} + rejected '
                                f'{rejected} + unresolved {unresolved} != '
                                f'total {total}')
            if METHODS3:
                if early + absentee + combined != total:
                    problems.append(f'{self.title} / {precinct}: early '
                                    f'{early} + absentee {absentee} + ED '
                                    f'{combined} != total {total}')
            elif early + combined != total:
                problems.append(f'{self.title} / {precinct}: early {early} '
                                f'+ combined {combined} != total {total}')

            def emit(name, votes, b=None):
                if b is None:
                    b = ('', '', '') if METHODS3 else ('', '')
                out_rows.append([county, precinct, office, district, '',
                                 name, votes] + list(b))
            for name in cand_names:
                emit(name, int(str(cells.get(name, 0)).replace(',', '')))
            if unresolved > 0:
                emit('Write-In', unresolved)
            emit('Ballots Cast', total,
                 (early, absentee, combined) if METHODS3
                 else (early, combined))
        # per-contest county verification against the Totals row
        for name in cand_names:
            if name not in self.totals:
                continue
            summed = sum(int(str(r.get(name, 0)).replace(',', ''))
                         for r in self.rows.values())
            if summed != int(str(self.totals[name]).replace(',', '')):
                problems.append(f'{self.title}: Totals {name} '
                                f'{self.totals[name]} != precinct sum '
                                f'{summed}')


METHODS3 = False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('pdf')
    ap.add_argument('--county', required=True)
    ap.add_argument('--out', required=True)
    ap.add_argument('--methods3', action='store_true',
                    help="3-method pages (Ottawa): Early/Absentee/Election "
                         "Day ballots cast as separate columns; the "
                         "breakdown = early_voting/absentee/election_day")
    args = ap.parse_args()

    out_rows = []
    problems = []
    contest = None
    global METHODS3
    METHODS3 = args.methods3
    with pdfplumber.open(args.pdf) as pdf:
        for page in pdf.pages:
            text = page.extract_text(x_tolerance=2) or ''
            if 'End of report' in text:
                break
            bands = header_bands(page)
            title = page_title(text)
            if not title:
                if bands:
                    problems.append('page with rotated headers but no title')
                continue  # cover pages carry neither
            if contest is not None and title != contest.title:
                contest.finish(args.county, out_rows, problems)
                contest = None
            if contest is None:
                contest = Contest(title)
            cands, aux = classify(bands)
            if cands:
                # Method pages carry no candidate bands; keep the ones
                # the candidate pages set (write-ins keep their printed
                # ' (W)' tag; cf. the committed Ionia file).
                contest.cand_names = pairs_to_candidates(cands)
            if 'rejected' not in ' '.join(n for _, n in aux).lower():
                # Montcalm's Dominion canvass prints no per-row
                # Rejected column: cast+under+over+unresolved falls
                # short of Total BC by the unprinted rejected count
                contest.seat_check = False
            roles = aux_roles([n for _, n in aux])
            # non-turnout aux bands, i.e. the bands that carry a numeric
            # cell in each row
            words = page.extract_words(x_tolerance=1.5)
            max_x = bands[-1][0] + 20
            numw = [w for w in words if NUM.match(w['text'])
                    and w['x0'] >= 105 and w['x0'] <= max_x]
            grouped = collections.defaultdict(list)
            for w in numw:
                grouped[round(w['top'])].append(w)
            tops = sorted(grouped)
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
            if METHODS3:
                label_words = [w for w in label_words
                               if w['top'] > prec_top + 3]
            row_tops = [sum(g) / len(g) for g in merged] if METHODS3 \
                else None
            cand_names = pairs_to_candidates(cands)
            aux_role_bands = [(n, r) for (x, n), r in
                              zip(aux, roles) if r != 'turnout']
            row_names = cand_names + [n for n, r in aux_role_bands
                                      if r == 'aux']
            method_names = [n for n, r in aux_role_bands
                            if r == 'method']
            n_row_cols = len(row_names)
            for group in merged:
                if group[0] < prec_top:
                    continue
                cells = sorted(grouped[group[0]], key=lambda w: w['x0'])
                if len(cells) < 3:
                    continue  # banner noise rows
                top = sum(group) / len(group)
                if METHODS3:
                    # Ottawa labels: 1- or 2-line, sandwiched before/after
                    # the value line, with the NEXT row's label line as
                    # close as 6-9pt — a fixed window fuses neighbors.
                    # Each label word belongs to its nearest row.
                    label = ' '.join(w['text'] for w in sorted(
                        (w for w in label_words
                         if min(range(len(row_tops)),
                                key=lambda i: abs(row_tops[i] - w['top']))
                         == row_tops.index(top)),
                        key=lambda w: (w['top'], w['x0'])))
                else:
                    label = ' '.join(w['text'] for w in sorted(
                        (w for w in label_words if abs(w['top'] - top) <=
                         8), key=lambda w: (w['top'], w['x0'])))
                values = [w['text'] for w in cells]
                n_exp = len(cand_names) + len(aux_role_bands)
                if len(values) != n_exp:
                    if len(values) == n_exp + 1 and not cand_names:
                        # Montcalm's no-candidate local contests print a
                        # phantom leading blank-candidate column
                        values = values[1:]
                    else:
                        problems.append(f'{contest.title} / {label!r}: '
                                        f'{len(values)} cells for '
                                        f'{len(cand_names) + len(aux_role_bands)} '
                                        f'columns')
                        continue
                if any(w.lower().startswith('totals') for w in label.split()):
                    if not row_names and method_names:
                        contest.method_totals.update(
                            zip(method_names, values))
                    else:
                        contest.totals.update(
                            zip(cand_names + [n for n, r in aux_role_bands],
                                values))
                    continue
                if n_row_cols and len(values) > n_row_cols and method_names:
                    # A narrow contest: the row's tail method cells split
                    # into the method dict.
                    d = contest.rows.setdefault(label, {})
                    d.update(zip(row_names, values[:n_row_cols]))
                    contest.method.setdefault(label, {}).update(
                        zip(method_names, values[n_row_cols:]))
                elif method_names and not row_names:
                    contest.method.setdefault(label, {}).update(
                        zip(method_names, values))
                else:
                    contest.rows.setdefault(label, {}).update(
                        zip(row_names, values))
        if contest is not None:
            contest.finish(args.county, out_rows, problems)

    with open(args.out, 'w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(['county', 'precinct', 'office', 'district', 'party',
                    'candidate', 'votes'] + (['early_voting', 'absentee',
                                              'election_day'] if METHODS3
                             else ['early_voting', 'election_day']))
        for row in out_rows:
            w.writerow(['' if v is None else v for v in row])
    print(f'Wrote {len(out_rows)} rows to {args.out}')
    for p in problems:
        print('PROBLEM:', p, file=sys.stderr)
    print(f'{len(problems)} problems', file=sys.stderr)


if __name__ == '__main__':
    main()
