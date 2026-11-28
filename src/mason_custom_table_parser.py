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
import difflib
import os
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
    'West Branch (Missaukee)': 'Missaukee',
    # Oscoda County townships also print inside the Roscommon report
    'Big Creek': 'Oscoda', 'Clinton': 'Oscoda', 'Comins': 'Oscoda',
    'Elmer': 'Oscoda', 'Greenwood': 'Oscoda', 'Mentor': 'Oscoda',
    'Mitchell': 'Oscoda'}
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
    # the rotated titles repeat a trailing 'State' word (e.g. 'State
    # Senator 32nd District State') — but keep 'Secretary of State'
    if not t.endswith('Secretary of State'):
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


def _subseq(cand, lc):
    """true when cand's words appear in lc in order (fuzzy per word) —
    the truncated rotated title of an overflow-continuation page."""
    cw, lw = cand.split(), lc.split()
    if len(cw) < 2:
        return False
    it = iter(lw)
    for w in cw:
        for g in it:
            if difflib.SequenceMatcher(None, w, g).ratio() >= 0.75:
                break
        else:
            return False
    return True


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

    CUR = ['?']
    last_contest = ['']

    def start_new(tA, tB=None):
        nonlocal contest, state, pending_title, pending_titleB
        contest = {'titleA': tA, 'titleB': tB, 'two_up': tB is not None,
                   'xsA': [], 'xsB': [], 'namesA': None, 'namesB': None,
                   'votesA': {}, 'votesB': {}, 'totalsA': None,
                   'totalsB': None, 'hdrA': [], 'hdrB': [],
                   'hdr_iA': [], 'hdr_iB': [], 'split_x': None}
        state, pending_title, pending_titleB = 'header', [], []

    X_TOL = 2.5      # chars of one rotated line share x0 within this
    CELL_GAP = 17    # lines of one header cell sit <= ~10 apart

    def build_names(hdr_chars, all_xs, col_cells=None):
        """header-cell text per value column (combined A/B indices).

        The page's value-header cell rects (when present) give the
        exact column grid; otherwise cells are cut at x gaps > CELL_GAP.
        Lines read by top order (party-tag lines print above the names).
        """
        chars = [c for c in hdr_chars]
        if not chars or not all_xs:
            return {}
        lines = []
        for c in sorted(chars, key=lambda cc: (cc['x0'], cc['top'])):
            L = lines[-1] if lines else None
            if L is not None and abs(c['x0'] - L['x0']) <= X_TOL and \
                    c['top'] >= L['lasttop'] - 1:
                L['text'] += c['text']
                L['lasttop'] = c['top']
                L['x1'] = max(L['x1'], c['x1'])
            elif L is not None and \
                    abs(c['top'] - L['lasttop']) <= 2.5 and \
                    0 <= c['x0'] - L['x1'] <= 14:
                L['text'] += c['text']   # horizontal word's next letter
                L['lasttop'] = c['top']
                L['x1'] = c['x1']
            else:
                lines.append({'x0': c['x0'], 'x1': c['x1'],
                              'lasttop': c['top'], 'text': c['text'],
                              'mintop': c['top']})
        names = {}
        if col_cells:
            for L in sorted(lines, key=lambda LL: LL['lasttop']):
                hit = None
                for x0, x1 in col_cells:
                    if x0 - 6 <= L['x0'] <= x1 + 6:
                        hit = (x0, x1)
                        break
                if hit is None:
                    continue
                xx = (hit[0] + hit[1]) / 2
                k = min(range(len(all_xs)),
                        key=lambda i: abs(all_xs[i] - xx))
                if abs(all_xs[k] - xx) > 26:
                    continue
                txt = ' '.join(L['text'].split())
                names.setdefault(k, []).append(
                    (-L['x0'], L['mintop'], txt))
        else:
            cells = []
            for L in sorted(lines, key=lambda LL: LL['x0']):
                if cells and L['x0'] - cells[-1]['x1'] <= CELL_GAP:
                    cells[-1]['lines'].append(L)
                    cells[-1]['x1'] = max(cells[-1]['x1'], L['x1'])
                else:
                    cells.append({'lines': [L], 'x1': L['x1']})
            for cell in cells:
                cx = (min(L['x0'] for L in cell['lines']) +
                      max(L['x1'] for L in cell['lines'])) / 2
                k = min(range(len(all_xs)),
                        key=lambda i: abs(all_xs[i] - cx))
                if abs(all_xs[k] - cx) > 26:
                    continue
                names.setdefault(k, []).extend(
                    (-L['x0'], L['mintop'], ' '.join(L['text'].split()))
                    for L in cell['lines'])
        out = {}
        for k, parts in names.items():
            seen = set()
            words = []
            for _, _, txt in sorted(parts):
                if txt not in seen:
                    seen.add(txt)
                    words.append(txt)
            out[k] = ' '.join(words)
        return out

    def classify(nm):
        low = nm.lower().replace(' ', '').replace('-', '')
        if low.startswith('write') and low.endswith('cast'):
            return 'writein2'
        if low.startswith('write'):
            return 'writein'
        if low.endswith('notassigned'):
            return 'drop'
        if 'cast' in low:
            return 'cast'
        if low.startswith('overvote') or low == 'overvotes':
            return 'over'
        if low.startswith('undervote') or low == 'undervotes':
            return 'under'
        if 'contest' in low or 'contesttotal' in low or \
                (low.startswith('total') and 'cast' not in low):
            return 'ctotal'
        return 'cand'

    def emit_contest(c):
        nonlocal contest
        last_contest[0] = (c['titleA'] or '') + ' ' + (c['titleB'] or '')
        tables = [('A', c['titleA'], c['votesA'])]
        if c['two_up']:
            tables.append(('B', c['titleB'], c['votesB']))
        all_xs = list(c['xsA'])
        off_b = 0
        if c['two_up'] and c['xsB']:
            off_b = len(all_xs)
            all_xs = all_xs + list(c['xsB'])
        names = build_names(c['hdr_chars'], all_xs,
                            c.get('cell_rects'))
        for which, title, votes in tables:
            office, district = map_office(title, args.county)
            xs = c['xsA'] if which == 'A' else c['xsB']
            if not xs:
                problems.append(f'{title}: no data columns')
                continue
            base = 0 if which == 'A' else off_b

            def find(cls):
                return next((k for k in range(len(xs))
                             if classify(names.get(base + k, '')) == cls),
                            None)
            w_i, o_i, u_i = find('writein'), find('over'), find('under')
            c_i, t_i = find('cast'), find('ctotal')
            is_sp = title.startswith('Straight Party')
            if is_sp:
                w_i = None
                if len(xs) == len(SP_COLS) + 2:
                    c_i, t_i, o_i, u_i = len(SP_COLS), len(xs) - 1, None, None
                elif len(xs) == len(SP_COLS) + 4:
                    c_i, t_i = len(SP_COLS), len(xs) - 1
                    o_i, u_i = c_i + 1, len(xs) - 2
                else:
                    problems.append(f'{title}: {len(xs)} columns for '
                                    f'straight party')
                    continue
            elif c_i is None:
                problems.append(f'{title}: tail columns unresolved '
                                f'{[names.get(base + k) for k in sorted(names)]}')
                continue
            # t_i may be None: the Contest Total column overflowed onto
            # a continuation page — no cast+over+under check then
            col = collections.defaultdict(dict)
            for label_, per in votes.items():
                for i, v in per.items():
                    col[i][label_] = v
            labels = list(votes.keys())
            for i in range(len(xs)):
                sums = sum(int(col[i][lb]) for lb in labels if lb in
                           col[i])
                tot = c['totals' + ('B' if which == 'B' else 'A')]
                csum = (tot or {}).get(i)
                if csum is not None and int(csum.replace(',', '')) != \
                        sums:
                    problems.append(f'SOURCE-GAP NOTE {title} col {i}: '
                                    f'itemized row sum {sums} != Totals '
                                    f'{csum}')
            for label_ in labels:
                cast = int(col[c_i][label_]) if label_ in col[c_i] else 0
                over = int(col[o_i][label_]) if o_i is not None and \
                    label_ in col[o_i] else 0
                under = int(col[u_i][label_]) if u_i is not None and \
                    label_ in col[u_i] else 0
                total = int(col[t_i][label_]) if t_i is not None and \
                    label_ in col[t_i] else 0
                wv = int(col[w_i][label_]) if w_i is not None and \
                    label_ in col[w_i] else 0
                if cast + over + under != total and o_i is not None and \
                        t_i is not None:
                    problems.append(f'{title} / {label_}: Cast {cast} + '
                                    f'Over {over} + Under {under} != '
                                    f'Total {total}')
                if title.startswith('Straight Party'):
                    for k, (nm, pt) in enumerate(SP_COLS):
                        v = int(col[k][label_]) if label_ in col[k] else 0
                        out_rows.append([args.county, label_, office,
                                         district, pt, nm, v])
                else:
                    cand_sum = 0
                    for i, xx in enumerate(xs):
                        nm = names.get(base + i)
                        if nm is None or classify(nm) != 'cand':
                            continue
                        v = int(col[i][label_]) if label_ in col[i] else 0
                        cand_sum += v
                        nm2 = ' '.join(nm.split())
                        if nm2.lower() == 'write-in' or \
                                classify(nm) != 'cand':
                            continue
                        m_tag = re.match(r'^(Dem|Rep|Lib|UST|Grn|NPA|NLP)'
                                         r'(.*)$', nm2)
                        party = ''
                        if m_tag:
                            party = PARTY.get(m_tag.group(1), '')
                            nm2 = ' '.join(m_tag.group(2).split())
                        out_rows.append([args.county, label_, office,
                                         district, party, nm2, v])
                    if wv and w_i is not None:
                        out_rows.append([args.county, label_, office,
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
        CUR[0] = pi
        for t, ws in merged:
            joined = ' '.join(w['text'] for w in ws)
            if stats_mode is None and 'STATIS' in joined.upper() and \
                    'STATE' not in joined.upper():
                stats_mode = True
                continue
            if t <= 63 and ws[0]['x0'] < 170:
                continue        # banner
            if re.search(r'Page \d+ of \d+', joined) or 'AM' in joined:
                continue
            label_cut = 170 if args.county.upper() == 'MASON' else 160
            ints = [w for w in ws
                    if NUM.fullmatch(w['text'].replace(',', ''))
                    and w['x0'] >= label_cut]
            label_words = [w for w in ws if w is None or (w in [
                x for x in ws if not (NUM.fullmatch(w['text'].replace(
                    ',', '')) and w['x0'] >= label_cut)])]
            label = ' '.join(w['text'] for w in label_words)

            # two-up pages: the two 'Precincts Reporting' runs bracket
            # the A/B boundary more tightly than the vote words — refine
            # the just-created contest's split
            reps = [w for w in ws if w['text'].lower() == 'reporting']
            if len(reps) >= 1 and contest is not None and \
                    contest.get('split_x'):
                nxt = next((w for w in ws if w['x0'] >
                            reps[0]['x1'] + 3), None)
                if nxt is not None:
                    hint = (reps[0]['x1'] + nxt['x0']) / 2
                    if 0 < contest['split_x'] - hint <= 30:
                        contest['split_x'] = hint
            # a precincts-reporting line ('54 of 56 Precincts Reporting')
            if re.search(r'Precincts? Reported|Precincts? '
                         r'Reporting', joined, re.I):
                if contest is not None:
                    # its words must not leak into the header-name band
                    contest.setdefault('skip_tops', []).append(t)
                continue
            # cross-county rows exist only in the Roscommon report
            # (e.g. its Logan/Hill names collide with Mason townships)
            cross = next((cc for pref, cc in CROSS_COUNTY.items()
                          if label.startswith(pref)), None) \
                if args.county.upper() == 'ROSCOMMON' else None

            # statistics rows: 3 ints + a pct word (4th numeric with %)
            pct = [w for w in ws if '%' in w['text']]
            if stats_mode and label.lower().startswith('totals'):
                stats_mode = False    # the statistics page's own Totals
                continue
            if stats_mode and pct and contest is None:
                if cross:
                    skipped_cross[label] = cross
                    continue
                label2 = norm_label(
                    re.sub(r'\s*\d+(?:\.\d+)?%\s*$', '', label).strip())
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
            nvf = len([i for i, w in enumerate(ws[:-1]) if
                       w['text'].upper() == 'VOTE' and
                       ws[i + 1]['text'].upper().startswith('FOR')])
            if nvf and not pending_title and state in ('header', 'data') \
                    and contest is not None:
                continue        # a continuation page's vote-line reprint
            if nvf:
                tw = [w for (_, ws2) in pending_title for w in ws2]
                cand = ' '.join(w['text'] for w in tw).strip().lower()
                if contest is not None:
                    # a wrapped-title reprint of the open contest's page
                    lc = ' '.join((contest['titleA'] or '').split()).lower()
                    if cand and _subseq(lc, cand):
                        pending_title = []
                        continue
                if contest is None and last_contest[0]:
                    lc = ' '.join(last_contest[0].split()).lower()
                    if cand and _subseq(cand, lc):
                        # an overflow-column continuation page: its rows
                        # duplicate columns already emitted
                        state, pending_title = 'skip', []
                        continue
                if nvf >= 2:
                    # the A/B boundary = the title band's left cell edge
                    # (each table's value columns live under it)
                    split_x = next((r['x1'] for r in
                                    sorted(page.rects,
                                           key=lambda r: r['x0'])
                                    if 60 <= r['width'] <= 360 and
                                    r['top'] < 105 and r['bottom'] >
                                    r['top'] + 5), 420)
                    tA = ' '.join(w['text'] for w in tw if w['x0'] < split_x)
                    tB = ' '.join(w['text'] for w in tw
                                  if w['x0'] >= split_x)
                    start_new(tA or '(?)', tB or '(?)')
                    contest['split_x'] = split_x
                else:
                    start_new(' '.join(w['text'] for w in tw))
                contest['vote_top'] = t
                pending_title = []
                continue

            if state == 'skip':
                # overflow-continuation page: drop the duplicated rows
                if label.lower().startswith('totals'):
                    state, pending_title = 'title', []   # page's own end
                    continue
                if not ints:
                    pending_title.append((t, ws))
                    continue
                continue

            if state == 'title':
                pending_title.append((t, ws))
                continue        # titles may end with a ward number

            if not ints:
                continue

            # data rows
            if contest is None:
                problems.append(f'row {label!r} before any contest')
                continue
            if len(ints) <= 1:
                # a wrapped title line whose trailing district/proposal
                # number reached the int list (data rows have >= 2 cols)
                pending_title.append((t, ws))
                continue
            two_up = contest['two_up']
            bound = contest.get('split_x') or 420
            ints_a = [w for w in ints if w['x0'] < bound]
            ints_b = [w for w in ints if w['x0'] >= bound]
            if state == 'header':
                if not contest['xsA']:
                    for w in (ints_a if two_up else ints):
                        contest['xsA'].append(round(w['x0']))
                if two_up and not contest['xsB'] and ints_b:
                    for w in ints_b:
                        contest['xsB'].append(round(w['x0']))
                skips = contest.get('skip_tops') or []
                hdr_chars = [c for c in chars
                             if contest['vote_top'] + 10 < c['top'] < t and
                             not any(abs(c['top'] - st) < 6
                                     for st in skips)]
                contest['hdr_chars'] = hdr_chars
                contest['cell_rects'] = sorted(set(
                    (round(r['x0']), round(r['x1'])) for r in page.rects
                    if 15 < r['width'] < 90 and r['top'] < 220 and
                    (r['bottom'] - r['top']) > 20))
                state = 'data'

            def assign(bucket_ints, xs):
                per = {}
                if not xs:
                    return per
                for w in bucket_ints:
                    xx = w['x0']
                    i = min(range(len(xs)), key=lambda k: abs(xs[k] - xx))
                    if abs(xs[i] - xx) > 20:
                        t0 = contest['titleA'] if contest is not None \
                            else '?'
                        problems.append(f'{t0} / {label[:28]}: value '
                                        f'{w["text"]!r} off column')
                        continue
                    per[i] = w['text'].replace(',', '')
                return per

            if two_up:
                if cross:
                    continue      # a neighboring county's row
                if not contest['xsA'] and ints_a:
                    for w in ints_a:
                        contest['xsA'].append(round(w['x0']))
                # two-sided matching: values within 20 of a known A (or
                # B) column take that side; the first value that matches
                # neither starts table B (A is full by the time B's
                # narrow first column prints)
                per_a, per_b = {}, {}
                for w in ints:
                    xx = round(w['x0'])
                    da = min((abs(xx - x) for x in contest['xsA']),
                             default=999)
                    db = min((abs(xx - x) for x in contest['xsB']),
                             default=999)
                    if da <= 20 and da <= db:
                        per_a[contest['xsA'].index(
                            min(contest['xsA'],
                                key=lambda x: abs(xx - x)))] = \
                            w['text'].replace(',', '')
                    elif db <= 20:
                        per_b[contest['xsB'].index(
                            min(contest['xsB'],
                                key=lambda x: abs(xx - x)))] = \
                            w['text'].replace(',', '')
                    elif not contest['xsB']:
                        contest['xsB'].append(xx)
                        per_b[0] = w['text'].replace(',', '')
                    else:
                        contest['xsB'].append(xx)
                        per_b[len(contest['xsB']) - 1] = \
                            w['text'].replace(',', '')
                if label == 'Totals':
                    contest['totalsA'] = per_a
                    contest['totalsB'] = per_b
                    emit_contest(contest)
                    contest = None
                    state = 'title'
                    pending_title = []
                    continue
                label2 = norm_label(label, cross)
                contest.setdefault('votesA', {})[label2] = per_a
                contest.setdefault('votesB', {})[label2] = per_b
            else:
                if cross:
                    continue      # a neighboring county's row
                per = assign(ints, contest['xsA'])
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


if __name__ == '__main__':
    main()
    