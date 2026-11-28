#!/usr/bin/env python3
"""Parse the ES&S 'Custom Table Report' two-up contest-table family:
Mason ('Custom Table Report Official Final Mason County only', 53pp) and
Roscommon ('Summary of Votes Cast - Roscommon OFFICIAL RESULTS', 60pp),
November 2026 general, text layer.

Page anatomy: banner lines, then contest blocks:

    TITLE / <vote line: 'VOTE FOR N'> / wrapped VERTICAL candidate
    headers (letters stack; the chars' CONTENT-STREAM order reads per
    column, columns draw left to right; a tag word leads: 'Dem',
    'Rep', 'Lib', 'UST', 'Grn'; Roscommon adds a second write-in
    column 'Totals Assigned Write-in: Not') / one row per precinct /
    'Totals <values>' countywide row.

Value columns per contest: [candidates..., (Write-in), (Not-Assigned
write-in pair), Cast Total Votes, Contest Total] — the roles come from
the header-column names ('writein'/'writein2'/'cast'/'ctotal');
candidates+writein == cast per row, and every column's precinct sums
== the printed Totals row.

NINE Mason pages and many Roscommon pages are two-up side-by-side
table pairs: the title line carries BOTH contests (split at x~470),
the vote line doubles ('VOTE FOR 1 VOTE FOR 1'), each data row's value
x's (<420 left table | >=420 right) attribute it, the two tables'
rows print in either order, and the Totals row doubles (split at x).

Page 0(-2) carries the STATISTICS table per precinct ('Registered
Voters - Total / Ballots Cast - Total / Ballots Cast - Blank / Voter
Turnout - %'): emit Registered Voters + Ballots Cast rows once per
precinct.  No counting-method columns exist; the CSV is the plain
seven-column header.

Precinct labels normalize per county (Mason: 'Pct'/'Prec' ->
'Precinct'; Roscommon: UPPERCASE 'AUSABLE TWP 1' ->
'Ausable Township, Precinct 1'; Roscommon prints neighboring counties'
precincts (Crawford/Ogemaw/Missaukee) all-zero — those rows are
skipped, tagged with their county in the problems log).

Checks: per row candidates+Write-in == Cast; Totals-verified column
sums.
"""
import argparse
import collections
import csv
import re
import sys

import pdfplumber

NUM = re.compile(r'^\d[\d,]*$')
TOWNS = {'Almira', 'Benzonia', 'Blaine', 'Colfax', 'Crystal Lake',
         'Gilmore', 'Homestead', 'Inland', 'Joyfield', 'Lake', 'Platte',
         'Weldon', 'Honor', 'Elberta', 'Beulah', 'Lake Ann',
         'Benzonia Township', 'Almira Township', 'Blaine Township',
         'Colfax Township', 'Crystal Lake Township', 'Gilmore Township',
         'Homestead Township', 'Inland Township', 'Joyfield Township',
         'Lake Township', 'Platte Township', 'Weldon Township',
         'City of Frankfort', 'Village of Beulah', 'Village of Honor',
         'Village of Lake Ann', 'Village of Elberta'}
SECTIONS = {'STATE', 'LEGISLATIVE', 'VILLAGE', 'SCHOOLS', 'COUNTY',
            'TOWNSHIP', 'CITY', 'LOCAL SCHOOL DISTRICT'}
CROSS_COUNTY = {
    'Beaver Creek': 'Crawford', 'Frederic': 'Crawford',
    'Grayling': 'Crawford', 'Lovells': 'Crawford',
    'Maple Forest': 'Crawford', 'South Branch': 'Crawford',
    'City of Grayling': 'Crawford', 'Bear Lake': 'Manistee',
    'Bouret': 'Missaukee', 'Clement': 'Missaukee',
    'Otsego Lake': 'Missaukee', 'Churchill': 'Missaukee',
    'Cumming': 'Missaukee', 'Edwards': 'Missaukee',
    'Foster': 'Missaukee', 'Goodar': 'Missaukee',
    'Hill': 'Ogemaw', 'Horton': 'Ogemaw', 'Klacking': 'Ogemaw',
    'Logan': 'Ogemaw', 'Mills': 'Ogemaw', 'Ogemaw': 'Ogemaw',
    'Rose': 'Ogemaw', 'West Branch (Ogemaw)': 'Ogemaw',
    'City of Rose City': 'Ogemaw', 'City of West Branch': 'Ogemaw',
    'Aetna': 'Missaukee', 'Butterfield': 'Missaukee',
    'Enterprise': 'Missaukee', 'Holland': 'Missaukee',
    'West Branch (Missaukee)': 'Missaukee'}
PARTY = {'Dem': 'DEM', 'Rep': 'REP', 'Lib': 'LIB', 'UST': 'UST',
         'Grn': 'GRN', 'Working Class': 'WCP', 'Natural Law': 'NL',
         'NPA': 'NPA', 'Democrat': 'DEM', 'Republican': 'REP',
         'Libertarian': 'LIB'}
SP_COLS = [('Democratic Party', 'DEM'), ('Republican Party', 'REP'),
           ('Libertarian Party', 'LIB'), ('U.S. Taxpayers Party', 'UST'),
           ('Green Party', 'GRN'), ('Working Class Party', 'WCP'),
           ('Natural Law Party', 'NL')]
CROSS = {
    'Grayling': 'Crawford', 'Beaver Creek': 'Crawford',
    'Frederic': 'Crawford', 'Lovells': 'Crawford',
    'Hill': 'Ogemaw', 'Horton': 'Ogemaw', 'Klacking': 'Ogemaw',
    'Logan': 'Ogemaw', 'Mills': 'Ogemaw', 'Ogemaw': 'Ogemaw',
    'Rose': 'Ogemaw', 'West Branch (Ogemaw)': 'Ogemaw',
    'City of Rose City': 'Ogemaw', 'City of West Branch': 'Ogemaw',
    'Aetna': 'Missaukee', 'Butterfield': 'Missaukee',
    'Enterprise': 'Missaukee', 'Holland': 'Missaukee',
    'West Branch (Missaukee)': 'Missaukee', 'Bear Lake': 'Manistee',
    'Bouret': 'Missaukee', 'Springville': 'Missaukee',
}
DISTRICTS = [
    (re.compile(r'^(?:REPRESENTATIVE IN CONGRESS|Representative in '
                r'Congress(?:ional)? District) ?(\d*)?$'), 'U.S. House'),
    (re.compile(r'^STATE SENATOR State Senate District (\d+)$'),
     'State Senate'),
    (re.compile(r'^Representative in State Legislature(?: State '
                r'Representative District)? ?(\d*)$'), 'State House'),
    (re.compile(r'^(?:STATE REPRESENTATIVE|Representative in State '
                r'Legislature) .*?District ?(\d+)$'), 'State House'),
    (re.compile(r'^JUDGE OF COURT OF APPEALS (.*)$'), 'Judge of Court of '
     'Appeals'),
    (re.compile(r'^JUDGE OF DISTRICT COURT (.*?)$'), 'Judge of District '
     'Court'),
    (re.compile(r'^JUDGE OF PROBATE COURT (.*?)$'), 'Judge of Probate '
     'Court'),
    (re.compile(r'^MASON COUNTY JUDGE OF (.*?)$'), 'Judge'),
    (re.compile(r'^STATE PROPOSAL (.*?)$'), 'State Proposal'),
]
RENAMES = {'GOVERNOR AND LIEUTENANT GOVERNOR': 'Governor',
           'ATTORNEY GENERAL': 'Attorney General',
           'UNITED STATES SENATOR': 'U.S. Senate',
           'STRAIGHT PARTY': 'Straight Party',
           'PROSECUTING ATTORNEY': 'Prosecuting Attorney',
           'COUNTY ROAD COMMISSIONER': 'County Road Commissioner',
           'SUPERVISOR Denton Township': 'Supervisor Denton Township'}


def map_office(title, county):
    t = ' '.join(title.split())
    t = re.sub(r'\s+State$', '', t)
    t = re.sub(r'\s*VOTE FOR (?:not more than )?\d+\s*$', '', t,
               flags=re.I).strip()
    for pat, name in DISTRICTS:
        m = pat.match(t)
        if m and (m.group(1) or name == 'U.S. House'):
            d = m.group(1) or '1'
            return name, d
    t = RENAMES.get(t.upper(), t) if t.isupper() else t
    return t, ''


def norm_label(label, cross=None):
    n = ' '.join(label.split())
    if county_uc:                       # Roscommon prints UPPERCASE
        words = []
        for wd in n.split():
            if wd.upper() in ('TWP',):
                words.append('Township')
            elif wd.upper() in ('PREC', 'PCT'):
                words.append('Precinct')
            elif wd.isdigit():
                words.append(wd)
            else:
                words.append(wd.title())
        n = ' '.join(words)
        if ',' not in n and re.search(r'Township|City|Village', n):
            n = re.sub(r'(Township|City|Village) (\d+)$',
                       r'\1, Precinct \2', n)
        elif re.search(r'^(City|Village) ', n):
            n = n.replace(' ', ' ', 1)
    if cross:
        n = f'{n} ({cross} County)'
    return n


def words_from_chars(chars):
    """chars (already in stream order) -> words split at gaps along the
    reading direction: vertical runs break at top gaps > 8, horizontal
    runs at x gaps > 8."""
    words, run, prev = [], [], None
    for c in chars:
        if prev is not None:
            same_col = abs(c['x0'] - prev['x0']) <= 3
            top_gap = c['top'] > prev['top']
            if (same_col and (c['top'] - prev['top']) > 8) or (
                    not same_col and
                    (abs(c['x0'] - prev['x1']) > 24 or top_gap)):
                words.append(''.join(x['text'] for x in run))
                run = []
        run.append(c)
        prev = c
    if run:
        words.append(''.join(x['text'] for x in run))
    return words


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('pdf')
    ap.add_argument('--county', required=True)
    ap.add_argument('--out', required=True)
    args = ap.parse_args()

    global county_uc
    out_rows = []
    problems = []
    p = pdfplumber.open(args.pdf)
    contest = None
    state = 'title'
    pending_title = []
    pending_titleB = []
    stats_mode = None
    county_uc = args.county.upper() == 'ROSCOMMON'
    skipped_cross = collections.Counter()

    def start_new(tA, tB=None):
        nonlocal contest, state, pending_title, pending_titleB
        contest = {'titleA': tA, 'titleB': tB, 'two_up': tB is not None,
                   'xsA': [], 'xsB': [], 'namesA': None, 'namesB': None,
                   'votesA': {}, 'votesB': {}, 'totalsA': None,
                   'totalsB': None, 'hdrA': [], 'hdrB': [],
                   'hdr_iA': [], 'hdr_iB': []}
        state, pending_title, pending_titleB = 'header', [], []

    def emit_contest(c):
        nonlocal contest
        tables = [('A', c['titleA'], c['votesA'])]
        if c['two_up']:
            tables.append(('B', c['titleB'], c['votesB']))
        for which, title, votes in tables:
            office, district = map_office(title, args.county)
            if which == 'A':
                xs, names = c['xsA'], c['namesA']
            else:
                xs, names = c['xsB'], c['namesB']
            if not xs:
                problems.append(f'{title}: no data columns')
                continue
            role = {}
            cand = []
            writein = []
            for i, nm in enumerate(names):
                low = nm.lower().strip()
                if low.startswith('write'):
                    role[i] = 'writein'
                    writein.append(i)
                    continue
                if args.county == 'Roscommon' and 'assigned' in low and \
                        'not' in low:
                    role[i] = 'writein2'      # dup of the write-in count
                    continue
                if 'cast' in low or 'totals cast' in low:
                    role[i] = 'cast'
                    continue
                if 'contest' in low or low in ('total',):
                    role[i] = 'ctotal'
                    continue
                role[i] = 'cand'
                cand.append((i, nm, i))
            c_i = next((k for k in sorted(role) if role[k] == 'cast'),
                       None)
            t_i = next((k for k in sorted(role) if role[k] == 'ctotal'),
                       None)
            if c_i is None or t_i is None:
                problems.append(f'{title}: tail columns unresolved '
                                f'{names}')
                continue
            w_i = writein[0] if writein else None
            col = collections.defaultdict(dict)
            for label, per in c['votes' + which].items():
                for i, v in per.items():
                    col[i][label] = v
            labels = list(c['votes' + which].keys())
            for i in range(len(xs)):
                sums = sum(int(col[i][lb]) for lb in labels if lb in
                           col[i])
                csum = c['totals' + which].get(i)
                if csum is not None and int(csum.replace(',', '')) != \
                        sums:
                    problems.append(f'{title} col {i}: precinct sum '
                                    f'{sums} != Totals {csum}')
            if title.startswith('Straight Party'):
                n_sp = len(SP_COLS)
            for label in labels:
                cast = int(col[c_i][label]) if label in col[c_i] else 0
                if title.startswith('Straight Party'):
                    for k, (nm, pt) in enumerate(SP_COLS):
                        v = int(col[k][label]) if label in col[k] else 0
                        out_rows.append([args.county, label, office,
                                         district, pt, nm, v])
                else:
                    for (nm, pt, k) in cand:
                        v = int(col[k][label]) if label in col[k] else 0
                        out_rows.append([args.county, label, office,
                                         district, pt, nm, v])
                    w_i = writein[0] if writein else None
                    wv = int(col[w_i][label]) if w_i is not None and \
                        label in col[w_i] else 0
                    if wv:
                        out_rows.append([args.county, label, office,
                                         district, '', 'Write-In', wv])

    for pi, page in enumerate(p.pages):
        chars = page.chars
        char_idx = {id(c): i for i, c in enumerate(chars)}
        groups = collections.defaultdict(list)
        for w in page.extract_words(x_tolerance=2):
            if w['text'].startswith('file://') or \
                    re.fullmatch(r'\d+/\d+', w['text']) or \
                    re.match(r'^Custom Table Report\b', w['text']):
                continue
            groups[round(w['top'])].append(w)
        merged = []
        for t in sorted(groups):
            ws = sorted(groups[t], key=lambda w: w['x0'])
            if merged and t - merged[-1][0] <= 2:
                merged[-1][1].extend(ws)
                continue
            merged.append((t, ws))
        for t, ws in merged:
            if t <= 63 and ws[0]['x0'] < 170:
                continue        # banner
            joined = ' '.join(w['text'] for w in ws)
            if re.search(r'Page \d+ of \d+', joined) or 'AM' in joined:
                continue
            ints = [w for w in ws
                    if NUM.fullmatch(w['text'].replace(',', ''))]
            label_words = [w for w in ws if w not in ints]
            label = ' '.join(w['text'] for w in label_words)

            # a precincts-reporting line ('54 of 56 Precincts Reporting')
            if re.search(r'Precincts? Reported|Precincts? '
                         r'Reporting', joined, re.I):
                continue
            cross = next((cc for pref, cc in CROSS_COUNTY.items()
                          if label.startswith(pref)), None)

            # statistics rows: 3 ints + a pct word (4th numeric with %)
            pct = [w for w in ws if '%' in w['text']]
            if stats_mode is None and \
                    re.search(r'STA.{0,2}TI.{0,2}C', joined.upper(), re.I):
                stats_mode = True
                continue
            if stats_mode and pct and contest is None:
                if cross:
                    skipped_cross[label] = cross
                    continue
                label2 = norm_label(label)
                vals = [v['text'].replace(',', '') for v in ints]
                out_rows.append([args.county, label2,
                                 'Registered Voters', '', '', '',
                                 vals[0]])
                out_rows.append([args.county, label2, 'Ballots Cast', '',
                                 '', '', vals[1]])
                continue
            if stats_mode:
                continue

            # the title's VOTE FOR N line(s): 'VOTE' may land in the
            # label words or, for two-up pages, twice in one line; a
            # two-up page's vote line also carries the 'Totals' of the
            # LEFT table?? — no: the boundary marker = nvf VOTE tokens
            nvf = len([w for w in ws if
                       w['text'].upper().startswith('VOTE')])
            if nvf and not pending_title and state in ('header', 'data') \
                    and contest is not None:
                continue        # a continuation page's vote-line reprint
            if nvf:
                tw = [w for (_, ws2) in pending_title for w in ws2]
                if nvf >= 2:
                    tA = ' '.join(w['text'] for w in tw if w['x0'] < 460)
                    tB = ' '.join(w['text'] for w in tw
                                  if w['x0'] >= 460)
                    start_new(tA or '(?)', tB or '(?)')
                else:
                    start_new(' '.join(w['text'] for w in tw))
                continue

            if not ints:
                if state == 'title':
                    pending_title.append((t, ws))
                    continue
                if state == 'header':
                    continue
                continue

            # data rows
            if contest is None:
                problems.append(f'row {label!r} before any contest')
                continue
            two_up = contest['two_up']
            ints_a = [w for w in ints if w['x0'] < 420]
            ints_b = [w for w in ints if w['x0'] >= 420]
            if state == 'header':
                if not contest['xsA']:
                    for w in (ints_a if two_up else ints):
                        contest['xsA'].append(round(w['x0']))
                if two_up and not contest['xsB'] and ints_b:
                    for w in ints_b:
                        contest['xsB'].append(round(w['x0']))
                # names from the header y-band chars
                hdrA = [c for c in chars
                        if c['top'] < t and c['x0'] < 420]
                hdrB = [c for c in chars
                        if c['top'] < t and c['x0'] >= 420]
                contest['hdrA'], contest['hdrB'] = hdrA, hdrB
                contest['hdr_iA'] = [char_idx[id(c)] for c in hdrA]
                contest['hdr_iB'] = [char_idx[id(c)] for c in hdrB]
                contest['namesA'] = _names(contest['hdr_iA'],
                                           contest['hdrA'],
                                           contest['xsA'])
                if two_up:
                    contest['namesB'] = _names(contest['hdr_iB'],
                                               contest['hdrB'],
                                               contest['xsB'])
                state = 'data'

            def assign(bucket_ints, xs):
                per = {}
                for w in bucket_ints:
                    xx = w['x0']
                    i = min(range(len(xs)), key=lambda k: abs(xs[k] - xx))
                    if abs(xs[i] - xx) > 20:
                        problems.append(f'{label[:30]}: value '
                                        f'{w["text"]!r} off column')
                        continue
                    per[i] = w['text'].replace(',', '')
                return per

            if two_up:
                if not contest['xsB'] and ints_b:
                    for w in ints_b:
                        contest['xsB'].append(round(w['x0']))
                    contest['namesB'] = _names(contest['hdr_iB'],
                                               contest['hdrB'],
                                               contest['xsB'])
                if not contest['xsA'] and ints_a:
                    for w in ints_a:
                        contest['xsA'].append(round(w['x0']))
                    contest['namesA'] = _names(contest['hdr_iA'],
                                               contest['hdrA'],
                                               contest['xsA'])
                per_a = assign(ints_a, contest['xsA'])
                per_b = assign(ints_b, contest['xsB'])
                if label == 'Totals':
                    contest['totalsA'] = per_a
                    contest['totalsB'] = per_b
                    emit_contest(contest)
                    contest = None
                    state = 'title'
                    pending_title = []
                    continue
                if not cross and all(not v or int(v) == 0
                                     for v in (list(per_a.values()) +
                                               list(per_b.values()))):
                    continue      # all-zero neighboring-county rows
                label2 = norm_label(label, cross)
                contest.setdefault('votesA', {})[label2] = per_a
                contest.setdefault('votesB', {})[label2] = per_b
            else:
                per = assign(ints, contest['xsA'])
                if not cross and all(not v or int(v) == 0
                                     for v in per.values()):
                    continue
                label2 = norm_label(label, cross)
                if label == 'Totals':
                    contest['totalsA'] = per
                    emit_contest(contest)
                    contest = None
                    state = 'title'
                    pending_title = []
                    continue
                contest.setdefault('votesA', {})[label2] = per

    if contest is not None:
        emit_contest(contest)

    with open(args.out, 'w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(['county', 'precinct', 'office', 'district', 'party',
                    'candidate', 'votes'])
        for r in out_rows:
            w.writerow(r)
    print(f'wrote {len(out_rows)} rows to {args.out}', file=sys.stderr)
    for pr in problems:
        print('PROBLEM:', pr, file=sys.stderr)
    print(f'{len(problems)} problems', file=sys.stderr)


def _names(hdr_i, hdr_chars, xs):
    """column names from the header-band chars (stream order)"""
    if not xs or not hdr_chars:
        return []
    cols = collections.defaultdict(list)
    for xx, top, ch, i in [(c['x0'], c['top'], c['text'], i)
                           for c, i in zip(hdr_chars, hdr_i)]:
        if ch.strip() == '':
            continue
        ii = min(range(len(xs)), key=lambda k: abs(xs[k] - xx))
        if abs(xs[ii] - xx) < 45:
            cols[ii].append((i, top, ch))
    names = []
    for k in sorted(cols):
        run, words, prev_top = [], [], None
        for i, top, ch in sorted(cols[k]):
            if prev_top is not None and abs(top - prev_top) > 8:
                words.append(''.join(run))
                run = []
            run.append(ch)
            prev_top = top
        if run:
            words.append(''.join(run))
        names.append(' '.join(words))
    return names


if __name__ == '__main__':
    main()
