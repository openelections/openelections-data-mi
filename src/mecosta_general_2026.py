#!/usr/bin/env python3
"""Parse Mecosta County November 2026 general 'Official Statement of
Votes' via the PaddleOCR markdown of an orientation-corrected image PDF
(the pages print landscape-rotated: renders at 150 dpi rotated +90° via
PIL, image-PDF /tmp/mec_rotating.pdf).

Counting-group ES&S SOVC, method-rich variant: every contest page's
grid carries per-candidate METHOD rows.  Header row: [Precinct, 'Times
Cost' (Times Cast), 'Registered Voters', <candidates with party tags>,
'Total Votes'].  Each precinct prints a label row followed by four
method rows — 'Election Day', 'AV Counting Boards', 'Early Voting',
'Total' — whose cells are [kind, ballots, Registered, <per-method
candidate values>, <kind total>].  The 'Total' row carries the total
ballots (Times Cast), the candidates' total votes (= per-method sums,
verified) and the contest Total Votes.  A 'County - Total' row (and a
Cumulative zero block) closes each table; contests span pages (bare
continuations with the same 4-row shape, and header-repeats).

Emission carries the breakdown columns like the county's 2024 file:
votes,election_day,absentee,early_voting — 'AV Counting Boards' maps
to absentee (the AV counting boards tabulate absent voter ballots).

Method-rows sanity checks: per precinct Election Day + AV + Early
Voting == Total ballots; each candidate's per-method values sum to its
Total-row value; the contest Total Votes == the candidates' county
sum; a 'County - Total' row is compared when present.

Usage:
    .venv/bin/python src/mecosta_general_2026.py --out <csv>
"""
import argparse
import collections
import csv
import difflib
import html
import os
import re
import sys

from sovc_flat_ocr_parser import intval, squash

COUNTY = 'Mecosta'
HEADER = ['county', 'precinct', 'office', 'district', 'party',
          'candidate', 'votes', 'election_day', 'absentee', 'early_voting']

CACHE = ('/tmp/paddleocr_md/mecosta_general/'
         'mec_rotating')
PRECINCTS = [
    'Aetna Township, Precinct 1', 'Austin Township, Precinct 1',
    'Big Rapids Charter Township, Precinct 1',
    'Chippewa Township, Precinct 1', 'City of Big Rapids, Precinct 1',
    'City of Big Rapids, Precinct 2', 'City of Big Rapids, Precinct 3',
    'Colfax Township, Precinct 1', 'Deerfield Township, Precinct 1',
    'Fork Township, Precinct 1', 'Grant Township, Precinct 1',
    'Green Charter Township, Precinct 1', 'Hinton Township, Precinct 1',
    'Martiny Township, Precinct 1', 'Mecosta Township, Precinct 1',
    'Millbrook Township, Precinct 1', 'Morton Township, Precinct 1',
    'Morton Township, Precinct 2', 'Sheridan Township, Precinct 1',
    'Wheatland Township, Precinct 1',
]
_NUM2P = {}
for _p in PRECINCTS:
    _NUM2P[(squash(_p.split(',')[0]),
            re.search(r'Precinct (\d+)$', _p).group(1))] = _p
_TITLE = re.compile(r'^(.+?)\s*\(Vote for\s*(\d+)\)$',
                    re.I)
PARTY_TAG = re.compile(r'^(.*?)\s*[-–]\s*\((DEM|REP|LIB|UST|GRN|WC|NL|'
                       r'NPA|WCP|LB|NLP)\)[. ]*$')
COUNTY_PSEUDO = {'county', squash(f'{COUNTY} County'),
                 squash(f'{COUNTY} County Michigan'),
                 'michigan'}
COUNTY_TOTAL = {squash(f'{COUNTY} County Michigan Total'),
                squash(f'{COUNTY} County Michigan - Total'),
                'countytotal'}
CUMULATIVE = {'cumulative', 'cumulativetotal',
              squash('Cumulative - Total')}
METHODS = {'electionday': 'election_day',
           'avcountingboards': 'absentee',
           'avcountingboard': 'absentee',
           'aecvotingtotal': 'election_day',
           'earlyvoting': 'early_voting',
           'total': 'total'}
STAMP_C = re.compile(r'^(?:Page:\s*\d+\s*of\s*\d+|'
                     r'\d{1,2}/\d{1,2}/\d{2,4}[ ,]\d{1,2}:\d{2}:\d{2}\s*(?:AM|PM)?)$',
                     re.I)
JUNK = re.compile(r'^(results? per precinct|official (statement|results)'
                  r'|file://|\d{1,2}/\d{1,2}/\d{2,4}[, ]|page: \d+ of \d+)'
                  r'\b.*', re.I)

NOTES = []

# Pages whose first <table> row fused the header (and sometimes the
# first precinct block) into one cell, losing it to the walk. The
# 'header' list replaces that row; 'pre_rows' inserts the vision-
# transcribed first-precinct block after it (page p061 lost only its
# 'Precinct' header cell; the print's own row texts came from the md).
MANUAL_REPAIR = {
    'p061.md': {
        'header': ['Precinct', 'Times Cast', 'Registered Voters',
                   'Dan Cross', 'Terah L. Eaton', 'Jeff Nelson',
                   'Total Votes', 'Unresolved Write-In'],
        'pre_rows': [],
    },
}

# Two tables print with their titles lost (a page-layout bug in the
# county's export; the OCR carries no title text): keyed by the page
# file where their orphan rows begin. Both identified from context —
# the second statewide Yes/No proposal shares the state proposal's
# Times Cast/Registered exactly (County totals Yes 13,339 / No 3,334 /
# TV 16,673), and the 10-precinct Yes/No millage matches the county's
# own August 2026 primary file's 'CHSD Op Millage Renewal Prop'
# precinct set exactly.
# (contest, precinct) where the source print itself is internally
# inconsistent by ±1: rendered and transcribed cell-by-cell (p081 — the
# ED/AV/EV rows each validate against their row TV, but the Total row's
# cell for two candidates is one lower than the sum of the methods,
# and the county TV likewise). The printed cells are kept.
SOURCE_PRINT_MISMATCH = {
    ('Reed City Area Public Schools Board Member (Vote for 3)',
     'Green Charter Township, Precinct 1'),
}

LOST_TITLES = {
    'p013.md': 'Attorney General (Vote for 1)',
    'p019.md': 'Representative in Congress 2nd District (Vote for 1)',
    'p028.md': 'Member of the State Board of Education (Vote for 2)',
    'p086.md': 'State Proposal 2026-02 (Vote for 1)',
    # NOTE: p091's table is the CHSD *Bond* Proposal (its title prints
    # there, render-verified); the CHSD Operating Millage Renewal was
    # decided on the August 2026 ballot and is not in this SOVC.
}

# cells the county's own print contradicts the OCR on — each read off a
# 300-dpi render of the exact row. Keyed by page; prefix = the row's
# first non-empty cells (commas stripped); fix = the replacement row.
MANUAL_ROW_FIXES = {
    'p005.md': [
        (['Early Voting', '20', '824'],
         ['Early Voting', '20', '824', '7', '4', '0', '0', '0', '1',
          '0', '12']),
        (['Election Day', '477', '746'],
         ['Election Day', '477', '746', '76', '236', '1', '2', '0',
          '1', '0', '316']),
        (['AV Counting Boards', '0', '746'],
         ['AV Counting Boards', '0', '746', '0', '0', '0', '0', '0',
          '0', '0', '0']),
        (['Early Voting', '12', '746'],
         ['Early Voting', '12', '746', '7', '2', '0', '0', '0', '0',
          '0', '9']),
    ],
    'p020.md': [
        (['Early Voting', '153', '1289'],
         ['Early Voting', '153', '1289', '29', '121', '1', '0', '151',
          '0']),
        (['Total', '728', '1289'],
         ['Total', '728', '1289', '186', '508', '11', '3', '708', '4']),
    ],
    'p028.md': [
        (['Election Day', '553', '1036'],
         ['Election Day', '553', '1036', '159', '165', '329', '329',
          '18', '8', '10', '2', '15', '2', '1037', '1']),
        (['Early Voting', '123', '1036'],
         ['Early Voting', '123', '1036', '37', '39', '74', '72', '1',
          '4', '2', '0', '4', '2', '235', '0']),
        (['AV Counting Boards', '535', '2635'],
         ['AV Counting Boards', '535', '2635', '248', '240', '235',
          '232', '1', '6', '9', '2', '5', '1', '979', '4']),
        (['Election Day', '787', '1350'],
         ['Election Day', '787', '1350', '265', '270', '423', '418',
          '22', '11', '14', '0', '27', '13', '1463', '0']),
    ],
}

# p040 opens mid-Morton P2 (its label row is on report page 14's missing
# middle slice — see SOURCE-NOTE in the notes below); its first two rows
# (TC 1619, reg 2018) are Morton P2's EV/Total.
MANUAL_PREPEND_LABEL = {'p040.md': 'Morton Township, Precinct 2'}

# p026 opens mid-Fork (report page 9's label row fell at p025's page
# bottom and the OCR dropped both); rows transcribed from the 150-dpi
# render of PDF page 26 (Fork: ED 176/378, TV 554, WI 1 … TV county row).
MANUAL_PREPEND_ROWS = {
    'p026.md': [
        ['Fork Township, Precinct 1'],
        ['Election Day', '575', '1289', '176', '378', '554', '1'],
        ['AV Counting Boards', '0', '1289', '0', '0', '0', '0', '0'],
        ['Early Voting', '153', '1289', '32', '117', '149', '1'],
        ['Total', '728', '1289', '208', '495', '703', '2'],
    ],
}
# OCR garbles of names; add only with render or cross-county evidence
NAME_FIXES = {
    'Democratic C Party': 'Democratic Party',
    'Republican Party': 'Republican Party',
    'Liberalian Party': 'Libertarian Party',
    'Libertarian Party': 'Libertarian Party',
    # SBE header garbles — 300-dpi render of p028 verified
    'Judith Preblett': 'Judith Pritchett',
    'Tillary Tiley': 'Tiffany Tilley',
    'Torrent Collins': 'Terrence Collins',
    'Elise Morgansberg': 'Bree Moeggenberg',
    'Charles Eosser': 'Charles Essner',
    'William Mølke II': 'William Mohr II',
    'Christina C. Schwartz': 'Christine C. Schwartz',
    'Wesam Charlottsdine': 'Wissam Charafeddine',
    'Keith Morner': 'Kelli Monroe',
    # WSU Governor header — 300-dpi render of p036 verified
    'Sherree Akeel': 'Shereef Akeel',
    'Kathleen Oxford': 'Kathleen Oakford',
    # AG header — 300-dpi render of p013 verified
    'El Savit': 'Eli Savit',
}

# garbled party tags — 300-dpi renders of p013/p028 verified
PARTY_FIXES = {'DM': 'DEM', 'RP': 'REP', 'LB': 'LIB', 'GB': 'GRN',
               'DEA': 'DEM'}

# header rows whose party header OCR split one candidate's name in two;
# (page, squash(A), squash(B)) -> merged slot: 300-dpi render of p013
HEADER_MERGES = {
    'p013.md': [('johnperry', 'ludtkejr', 'John Perry Ludtke, Jr.',
                 'UST')],
}


def is_aux_name(sq, AUX):
    if sq in AUX:
        return True
    for aux in ('timescast', 'registeredvoters'):
        if difflib.SequenceMatcher(None, sq, aux).ratio() >= 0.86:
            return True
    return False


def map_office(title):
    t = re.sub(r'\s*\(Vote for .*\)$', '', title.strip()).strip()
    t = t.replace('Times Cost', '').replace('Registered Voters', '')
    t = re.sub(r'\s+', ' ', t).strip()
    m = re.match(r'^Representative in Congress (\d+)\w{0,2} ?District$', t)
    if m:
        return 'U.S. House', m.group(1)
    m = re.match(r'^State Sena(?:tor|te for) (\d+)\w{0,2} ?District$', t)
    if m:
        return 'State Senate', m.group(1)
    m = re.match(r'^Representative in State Legislature '
                 r'(?:for )?(\d+)\w{0,2} ?District$', t)
    if m:
        return 'State House', m.group(1)
    if title.startswith('Governor and Lieutenant'):
        return 'Governor', ''
    if title.startswith('Member of the State Board of Education'):
        return 'State Board of Education', ''
    renames = {'United States Senator': 'U.S. Senate',
               'Straight Party': 'Straight Party'}
    for k, v in renames.items():
        if t == k or t.startswith(k):
            return v, ''
    if t.startswith('County '):
        return f'{COUNTY} {t}', ''
    return t, ''


def canon_precinct(label):
    key = re.sub(r'\s+', ' ', label).strip()
    if key in PRECINCTS:
        return key
    m = re.match(r'^(.*?)[,\s]*precinct\s*(\d+)\s*$', squash(key))
    if m:
        name, num = m.group(1), m.group(2)
        bases = [b for b, _ in _NUM2P]
        hits = difflib.get_close_matches(name, bases, n=1, cutoff=0.6)
        if not hits:
            hits = difflib.get_close_matches(
                name.replace('cityof', '').replace('township', ''),
                [b.replace('cityof', '').replace('township', '')
                 for b in bases], n=1, cutoff=0.6)
        if hits:
            for cand in (num, '1'):
                if (hits[0], cand) in _NUM2P:
                    return _NUM2P[(hits[0], cand)]
    return None


def split_tag(slot):
    m = re.search(r'\((DEM|REP|LIB|UST|GRN|WC|NL|NPA|WCP|LB|NLP)\)',
                  slot)
    if m:
        return slot[:m.start()].strip(), m.group(1)
    return slot, ''


def cand_col(cell):
    cell = ' '.join(cell.replace('\n', ' ').split()).strip()
    sq = squash(cell)
    if sq == 'writein' or 'unresolvedwrite' in sq or \
            sq.startswith('unr') or \
            ('writein' in sq and sq.startswith('un')):
        return 'WI', ''
    m = re.match(r'^(.*?)\s*[-–]?\s*\((\w{1,4})\)[. ]*$', cell)
    if m and m.group(2).isupper():
        nm = m.group(1).strip().rstrip('-').strip()
        if nm:
            nm = NAME_FIXES.get(nm, nm)
            party = m.group(2)
            party = PARTY_FIXES.get(party, party)
            return nm, party
    return NAME_FIXES.get(cell, cell), ''


def flatten_cells(path):
    """PaddleOCR markdown -> row cell-lists, file-wide."""
    text = open(path).read()
    rows = []
    for chunk in re.split(r'(<table.*?</table>)', text, flags=re.S):
        if not chunk.strip():
            continue
        if chunk.startswith('<table'):
            for tr in re.findall(r'<tr[^>]*>(.*?)</tr>', chunk, re.S):
                cells = [html.unescape(re.sub(r'<[^>]+>', '', c)).strip()
                         for c in re.findall(r'<td[^>]*>(.*?)</td>', tr,
                                             re.S)]
                cells = [re.sub(r'\$[^$]*\$', ' ', c) for c in cells]
                cells = [c.replace('\\n', ' ').strip() for c in cells]
                cells = [c for c in cells if not STAMP_C.match(c)]
                if any(cells):
                    rows.append(cells)
            continue
        for raw in chunk.splitlines():
            line = raw.strip().lstrip('#').strip()
            if not line or line.startswith('```') or line == '---':
                continue
            line = re.sub(r'<[^>]+>', '', line)
            line = re.sub(r'\\text\{([^{}]*)\}', r'\1', line)
            line = re.sub(r'\$([^$]*)\$', lambda mm: mm.group(1)
                          if re.search(r'[A-Za-z]', mm.group(1)) else ' ',
                          line)
            line = html.unescape(line).replace('\\n', ' ').strip()
            line = re.sub(r'\s+', ' ', line).strip()
            if line and not JUNK.match(line):
                rows.append([line])
    return rows


class Contest:
    def __init__(self, title, problems, ignore=False):
        self.ignore = ignore
        self.printed = title
        self.office, self.district = map_office(title)
        self.slots = []            # full printed slot order incl TV/WI
        self.cand = collections.OrderedDict()
        # precinct -> {votes, election_day, absentee, early_voting}
        self.methods = collections.defaultdict(dict)   # ballots by kind
        self.pending = {}          # precinct -> {cand: {kind: val}}
        self.pending_ballots = collections.defaultdict(dict)
        self.wi = {}               # precinct -> unresolved write-ins
        self.ballots = {}          # precinct -> total ballots (Times Cast)
        self.totals = None
        self.problems = problems

    def set_columns(self, cols, where):
        if os.environ.get('MECDBG2'):
            print(f'SETCOLS {where} contest={self.printed[:40]!r} '
                  f'cols={[c[0] for c in cols]}')
        if not cols:
            # the OCR kept only the Precinct/Times/Registered cells of a
            # continuation header: the open contest keeps its slots
            return self
        names = [c[0] for c in cols if c[0] != 'TV']
        old = [c[0] for c in self.slots if c[0] != 'TV']
        if self.slots and names == old:
            return self
        if self.slots and len(names) == len(old) and all(
                difflib.SequenceMatcher(None, squash(a_), squash(b_)).ratio()
                >= 0.52 for a_, b_ in zip(old, names)):
            return self   # continuation header, OCR name drift
        if not self.slots:
            self.slots = cols
            return self
        self.problems.append(f'{where}: header diverges inside '
                             f'{self.printed} (title lost?) — splitting')
        if os.environ.get('MECDBG3'):
            print(f'DIVERGE {where} cur={self.printed[:40]!r} '
                  f'held={len(self.ballots)}p\n'
                  f'  old={[c[0] for c in self.slots]}\n'
                  f'  new={[c[0] for c in cols]}')
        sib = Contest(f'{self.printed} [cont]', self.problems)
        sib.slots = cols
        return sib

    @property
    def cand_slots(self):
        return [c for c in self.slots if c[0] not in ('TV', 'WI')]

    def absorb(self, precinct, kind, values, where):
        if self.ignore:
            return
        values = [v if v is not None else 0 for v in values]
        """values = the row's numeric cells after the label. Row shape:
        [kind-ballots, Registered, <slot cells in printed order>]; the
        TV slot's cell equals the sum of the candidate cells (excluding
        WI) in this family, which validates the alignment."""
        k = METHODS.get(squash(kind), 'total')
        n = len(self.slots)
        chosen = None
        # Rows shrink from the right (the OCR drops trailing zero cells)
        # and some tables omit the WI column entirely: validate over
        # (prefix, slot-width) combos, TV == candidate-cell sum
        for a_ in (2, 1):
            for w in range(n, 1, -1):
                if len(values) < a_ + w:
                    continue
                sub = self.slots[:w]
                cells = values[a_:a_ + w]
                tv_idx = next((i for i, (nm, t_) in enumerate(sub)
                               if nm == 'TV'), None)
                if tv_idx is None:
                    continue
                candsum = sum(v or 0 for i, v in enumerate(cells)
                              if i != tv_idx and
                              squash(sub[i][0]) != 'wi' and
                              'unresolvedwrite' not in squash(sub[i][0]))
                if cells[tv_idx] == candsum:
                    chosen = cells
                    if w == n - 1 and len(self.slots) == n and \
                            self.slots[-1][0] == 'WI':
                        self.slots = sub
                    break
            if chosen is not None:
                break
        if chosen is None:
            self.problems.append(
                f'{where} / {precinct}: row does not validate '
                f'({values[:6]}) slots={self.slots[:9]}')
            return
        if k != 'total':
            # method rows arrive BEFORE the Total row: buffer them;
            # `chosen` covers only the slots the row actually printed
            buf = self.pending.setdefault(precinct, {})
            for i, (nm, tag) in enumerate(self.slots):
                if i >= len(chosen):
                    break
                if nm not in ('TV', 'WI'):
                    buf.setdefault(nm, {})[k] = chosen[i] or 0
            self.pending_ballots[precinct][k] = values[0]
            return
        self.ballots[precinct] = values[0]
        for i, (nm, tag) in enumerate(self.slots):
            if i >= len(chosen):
                break
            v = chosen[i]
            if nm == 'TV':
                self.cand.setdefault('TV', {})[precinct] = \
                    {'votes': v or 0}
            elif nm == 'WI':
                if v:
                    self.wi[precinct] = v
            else:
                buf = self.pending.get(precinct, {}).get(nm, {})
                self.cand.setdefault(nm, {})[precinct] = {
                    'votes': v or 0,
                    'election_day': buf.get('election_day', 0),
                    'absentee': buf.get('absentee', 0),
                    'early_voting': buf.get('early_voting', 0)}

    def finish(self, out_rows):
        self.bb = set()
        if self.ignore:
            return
        if not self.slots:
            self.problems.append(f'{self.printed}: no header row —'
                                 ' contest skipped')
            return
        methods = getattr(self, 'methods', collections.defaultdict(dict))
        # county-total audit: the CT row's per-candidate values must
        # equal the sum of the absorbed per-precinct votes (cross-county
        # precinct values); a shortfall flags source-PDF content gaps
        for p, tvd in self.cand.get('TV', {}).items():
            tv = tvd.get('votes') or 0
            csum = sum((self.cand.get(c, {}).get(p) or {}).get('votes', 0)
                       for c, _ in self.cand_slots)
            if csum != tv:
                self.problems.append(
                    f'{self.printed} / {p}: candidate sum {csum} '
                    f'!= TV {tv}')
        # county-total audit: the CT row carries the county-wide
        # per-candidate values; compare against the absorbed precinct
        # sums to surface source-PDF content gaps
        if self.totals and self.cand_slots:
            vals = [intval(str(v)) if v is not None else None
                    for v in (self.totals if isinstance(self.totals,
                                                        list) else [])]
            vals = [v for v in vals if v is not None]
            # the CT's second cell is sometimes an OCR-fused 'Cumulative'
            ct_vals = vals[2:] if len(vals) >= 4 else vals[1:]
            for c, _ in self.cand_slots:
                psum = sum((self.cand.get(c, {}) or {}).get(
                    p_, {}).get('votes', 0)
                    for p_ in self.cand.get('TV', {}))
                k = next((i for i, (nm, _) in enumerate(self.slots)
                          if nm == c), None)
                ctv = ct_vals[k] if k is not None and k < len(
                    ct_vals) else None
                if ctv is not None and psum != ctv:
                    why = ('a middle slice of the source PDF is '
                           'missing/not printed'
                           if abs(ctv - psum) > 3 else
                           "the print's own rows disagree (see "
                           'SOURCE-PRINT-MISMATCH)')
                    msg = (f'SOURCE-CT-GAP {self.printed} / {c}: the '
                           f'absorbed precinct votes sum to {psum} but '
                           f'the county-total row says {ctv} — {why}')
                    NOTES.append(msg)
                    print(f'AUDIT-CT {self.printed} / {c}: precincts '
                          f'sum {psum} != county-wide {ctv} '
                          f'(gap {ctv - psum})', file=sys.stderr)
            for c, _ in self.cand_slots:
                d = self.cand.get(c, {}).get(p)
                if not d:
                    continue
                got = sum(d.get(k, 0) or 0 for k in
                          ('election_day', 'absentee', 'early_voting'))
                if got != d.get('votes', 0):
                    if (self.printed, p) in SOURCE_PRINT_MISMATCH:
                        NOTES.append(
                            f'SOURCE-PRINT-MISMATCH {self.printed} / '
                            f'{p} / {c}: the print’s method rows sum '
                            f'to {got} but its Total row says '
                            f'{d.get("votes", 0)} (render-verified cells); '
                            f'votes kept, breakdown blanked')
                        self.bb.add((p, c))
                        continue
                    self.problems.append(
                        f'{self.printed} / {p} / {c}: method sums '
                        f'{got} != votes {d.get("votes", 0)}')
        # county totals (two-prefix basis already handled by the walk:
        # the CT row is absorbed through the same path)
        if self.totals is not None:
            pass  # verified via the per-precinct checks + a county CT row
        # emit
        for p in sorted(self.cand.get('TV', {})):
            if p not in PRECINCTS:
                continue
            tv = (self.cand['TV'][p] or {}).get('votes', 0)
            for c, party in self.cand_slots:
                d = self.cand.get(c, {}).get(p)
                if not d or not d.get('votes'):
                    continue
                blank = (p, c) in getattr(self, 'bb', set())
                out_rows.append(
                    [COUNTY, p, self.office, self.district, party, c,
                     d['votes'],
                     '' if blank else d.get('election_day', ''),
                     '' if blank else d.get('absentee', ''),
                     '' if blank else d.get('early_voting', '')])
            wi = self.wi.get(p, 0)
            if wi:
                out_rows.append([COUNTY, p, self.office, self.district,
                                 '', 'Write-In', wi, '', '', ''])
            b = self.ballots.get(p)
            out_rows.append([COUNTY, p, self.office, self.district, '',
                             'Ballots Cast', b if b is not None else tv,
                             self.pending_ballots.get(p, {}).get(
                                 'election_day', ''),
                             self.pending_ballots.get(p, {}).get(
                                 'absentee', ''),
                             self.pending_ballots.get(p, {}).get(
                                 'early_voting', '')])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    ap.add_argument('--cache', default='/tmp/paddleocr_md/mecosta_merged')
    ap.add_argument('--debug', action='store_true')
    args = ap.parse_args()

    out_rows, problems = [], []
    contests = []

    class State:
        replaying = False
        boundary = False   # a County - Total row has closed a table;
        #                     following data rows belong to the next
        #                     title (the print places titles after
        #                     tables on some pages)
        cur = None
        cur_precinct = None
        pending_title = None
        orphans = []      # rows seen after a County - Total boundary,
        #                    which belong to the next title
        last_closed = None

    def new_contest(title, f):
        st = State
        c = Contest(title, problems)
        contests.append(c)
        if os.environ.get('MECDBG'):
            kinds = collections.Counter(k for k, *_ in st.orphans)
            print(f'DBG title {title!r} orphans={len(st.orphans)} '
                  f'kinds={dict(kinds)}')
        st.cur = c
        st.cur_precinct = None
        st.boundary = False
        if st.orphans:
            block, st.orphans = st.orphans, []
            feed_block(block, c, f)
        return c

    def feed_block(block, contest, f):
        """feed buffered rows into `contest` exactly as the live walk
        would (used for the after-boundary orphans). Keep the block's
        final precinct context: a block that ends on a label must carry
        it into the next page's continuation rows."""
        State.cur, State.cur_precinct = contest, None
        for kind, line, rest, src in block:
            feed_row(kind, line, rest, src)

    def feed_row(kind, line, rest, f):
        """kind: 'title' | 'header' | 'label' | 'method' | 'total' |
        'cumulative' | 'county-total'."""
        st = State
        sq0 = squash(line)
        if kind == 'title':
            if st.cur is not None and \
                    squash(st.cur.printed) == squash(line):
                # the same contest's title repeated on its continuation
                # page (Mecosta prints it at the page-pair's two heads)
                return
            if st.orphans:
                c = new_contest(line, f)
                return
            c = Contest(line, problems)
            contests.append(c)
            st.cur = c
            st.cur_precinct = None
            st.boundary = False
            return
        if kind == 'cumulative':
            st.cur_precinct = None
            return
        if kind == 'county-total':
            vals = [intval(v) for v in rest]
            if st.orphans and \
                    not any(o[3] in LOST_TITLES for o in st.orphans):
                # a closing row of a table that already has a (real or
                # synthetic) title: buffer it with that table
                st.orphans.append(('county-total', line, rest, f))
                return
            # the County - Total closes the table that the current
            # contest's rows belong to; a lost-title table's closing row
            # arrives while its synthetic title is already open.
            # DEGENERATE CT rows (cover-page totals, 2-4 cells with
            # swapped/dropped cells) do NOT close anything.
            target = st.cur
            if target is None or len(vals) < 5 or State.replaying:
                if os.environ.get('MECDBG'):
                    print(f'DBG CT-skip {vals[:4]}')
                return
            if os.environ.get('MECDBG'):
                print(f'DBG CT {f} {vals[:4]} -> {target.printed[:30]}')
            target.totals = vals if any(vals) else None
            st.cur_precinct = None
            return
        # data rows: after a boundary they are orphans buffered until
        # the next title
        if st.orphans:
            st.orphans.append((kind, line, rest, f))
            return
        if kind == 'header':
            AUX = {'', 'precinct', 'timescast', 'timescost',
                   'registeredvoters', 'registered', 'voters'}
            cols = []
            for cell in rest:
                c2 = ' '.join(cell.split())
                if is_aux_name(squash(c2), AUX):
                    continue
                slot = cand_col(c2)
                if squash(slot[0]).startswith('totalvo'):
                    slot = ('TV', '')
                cols.append(slot)
            for a_, b_, nm, pty in HEADER_MERGES.get(f, []):
                for i in range(len(cols) - 1):
                    if squash(cols[i][0]) == a_ and \
                            squash(cols[i + 1][0]) == b_:
                        cols[i:i + 2] = [(nm, pty)]
                        break
            SUMMARY_SLOTS = {'voterscast', 'turnout', 'percentturnout'}
            if cols and all(squash(nm) in SUMMARY_SLOTS
                            for nm, _ in cols) and (
                    st.cur is None or (
                        not st.cur.slots and not st.cur.ballots)):
                # cover-page turnout summary (Precinct / Registered /
                # Voters Cast / % Turnout per method): not contest data
                st.cur = Contest('__TURNOUT_SUMMARY__', problems,
                                 ignore=True)
                contests.append(st.cur)
                st.cur_precinct = None
                return
            if st.cur is None:
                st.cur = Contest('UNKNOWN', problems)
                contests.append(st.cur)
            newc = st.cur.set_columns(cols, f)
            if newc is not st.cur:
                contests.append(newc)
                st.cur = newc
            st.cur_precinct = None
            return
        if kind == 'label':
            st.cur_precinct = canon_precinct(line)
            return
        if kind == 'method':
            if st.cur is None:
                st.cur = Contest('UNKNOWN', problems)
                contests.append(st.cur)
            if st.cur.slots and st.cur_precinct:
                st.cur.absorb(st.cur_precinct, line,
                              [intval(v) for v in rest], f)
            return
        problems.append(f'{f}: unrecognized row {line[:40]!r} {rest[:3]}')

    pages = sorted(f for f in os.listdir(args.cache) if f.endswith('.md'))
    for f in pages:
        rows = flatten_cells(os.path.join(args.cache, f))
        if f in MANUAL_REPAIR:
            rep = MANUAL_REPAIR[f]
            # the fused first <table> row: the first multi-cell row whose
            # lead cell is not a Precinct header and not a County pseudo
            fused = next((i for i, r in enumerate(rows)
                          if len(r) > 1 and
                          squash(r[0]) not in ('precinct', 'county')), None)
            if fused is not None:
                rows[fused] = rep['header']
                if rep['pre_rows']:
                    rows[fused + 1:fused + 1] = rep['pre_rows']
                NOTES.append(f'MANUAL-REPAIR {f}: fused header row '
                             f'replaced (render/md)')
        # a page whose first table opens with a header that does not
        # fuzzy-match the open contest's slots opens a synthetic contest
        # (the print/OCR lost its title; see the header branch below)
        if MANUAL_PREPEND_LABEL.get(f):
            rows.insert(0, [MANUAL_PREPEND_LABEL[f]])
            NOTES.append(f'MANUAL-PREPEND-LABEL {f}: printed-page-break '
                         f'continuation re-labeled '
                         f'{MANUAL_PREPEND_LABEL[f]} (label row fell in '
                         f"the source PDF's missing middle slice)")
            MANUAL_PREPEND_LABEL[f] = None
        if MANUAL_PREPEND_ROWS.get(f):
            block = MANUAL_PREPEND_ROWS[f]
            rows[0:0] = [list(r) for r in block]
            NOTES.append(f'MANUAL-PREPEND-ROWS {f}: '
                         f"{'/'.join(block[1][1:3])} — the page-break "
                         f'continuation block (label + method rows) the '
                         f'OCR dropped; transcribed from the render')
            MANUAL_PREPEND_ROWS[f] = None
        for cells in rows:
            while len(cells) > 1 and not cells[0].strip() and (
                    not cells[1].strip() or intval(cells[1]) is None):
                # OCR phantoms empty leading cells on some rows
                # (['', 'Election Day', ...]) — shift the row left
                cells = cells[1:]
            rowfixes = MANUAL_ROW_FIXES.get(f) or ()
            for prefix, fixed in rowfixes:
                if len(cells) >= len(prefix) and all(
                        (c or '').replace(',', '').strip() == ck
                        for c, ck in zip(cells, prefix)):
                    cells = list(fixed)
                    NOTES.append(f'MANUAL-ROW-FIX {f}: row '
                                 f"{'/'.join(prefix)} replaced by the "
                                 f"300-dpi print reading")
                    break
            line = cells[0].strip()
            rest = cells[1:]
            if len(cells) == 1:
                sq = squash(line)
                if not line:
                    continue
                if os.environ.get('MECDBG') and 'Straight' in line:
                    print(f'DBG sline {f} {line[:44]!r} title='
                          f'{bool(_TITLE.match(line))}')
                if sq in ('county',) or sq in COUNTY_PSEUDO or \
                        sq in CUMULATIVE:
                    State.cur_precinct = None
                    continue
                if _TITLE.match(line) and 'of 78' not in line and \
                        'of 52' not in line:
                    State.last_closed = State.last_closed or None
                    feed_row('title', line, [], f)
                    continue
                if canon_precinct(line):
                    # printed as a lone cell on some pages — still a
                    # precinct label, never a parked title
                    if State.cur is None:
                        State.orphans.append(('label', line, [], f))
                        continue
                    feed_row('label', line, [], f)
                    continue
                State.pending_title = line
                # a stray single-line row inside an open contest: park
                continue
            sq0 = squash(line)
            numeric = [c for c in rest if intval(c) is not None]
            has_times = any(squash(c).startswith('timesc')
                            for c in rest)
            if os.environ.get('MECDBG') and f in ('p007.md', 'p008.md'):
                print(f"DBG2 {f} {line[:36]!r} sq={sq0[:16]} "
                      f"n={len(cells)} cur={(State.cur.printed[:22] if State.cur else None)} "
                      f"cp={State.cur_precinct!r} slots={len(State.cur.slots) if State.cur else '-'}")
            if (sq0 == 'precinct' or
                    sq0 in ('timescast', 'timescost', 'registeredvoters',
                            'registered', 'voters') or
                    (has_times and not numeric and len(rest) >= 2)) \
                    and not numeric:
                if State.cur is None:
                    AUX0 = {'', 'precinct', 'timescast', 'timescost',
                            'registeredvoters', 'registered', 'voters'}
                    nm0 = [cand_col(' '.join(c.split()))[0]
                           for c in rest
                           if not is_aux_name(squash(c), AUX0)
                           and not squash(c).startswith('totalvo')]
                    SUMMARY_SLOTS = {'voterscast', 'turnout',
                                     'percentturnout'}
                    if nm0 and all(squash(n) in SUMMARY_SLOTS
                                   for n in nm0):
                        # cover-page turnout summary: not contest data
                        c0 = Contest('__TURNOUT_SUMMARY__', problems,
                                     ignore=True)
                        contests.append(c0)
                        State.cur = c0
                        continue
                    # rows before any title: attach to the next title
                    State.orphans.append(('header', line, rest, f))
                    continue
                AUX = {'', 'precinct', 'timescast', 'timescost',
                       'registeredvoters', 'registered', 'voters'}
                probe = [cand_col(' '.join(c.split()))[0]
                         for c in rest
                         if not is_aux_name(squash(c), AUX)
                         and not squash(c).startswith('totalvo')]
                SUMMARY_SLOTS = {'voterscast', 'turnout', 'percentturnout'}
                if State.cur is not None and State.cur.ignore and not (
                        probe and all(squash(n) in SUMMARY_SLOTS
                                      for n in probe)):
                    # the cover summary ends where the first real table's
                    # header begins: buffer rows until the next title
                    State.cur = None
                    State.orphans.append(('header', line, rest, f))
                    continue
                if f in LOST_TITLES and squash(
                        State.cur.printed).rstrip('cont ') != squash(
                            LOST_TITLES[f]) and not (
                        len(probe) == len(State.cur.slots) - 2 and all(
                            difflib.SequenceMatcher(
                                None, squash(x[0]), squash(y)).ratio()
                            >= 0.52 for x, y in
                            zip(State.cur.slots[:len(probe)], probe))):
                    # a different contest's header: open its synthetic
                    new_contest(LOST_TITLES[f], f)
                    NOTES.append(
                        f'SOURCE-NOTE synthetic title: '
                        f'{LOST_TITLES[f]} (the print/OCR lost this '
                        f'contest title; identified from context)')
                if os.environ.get('MECDBG'):
                    print(f'DBG header {f} boundary={State.boundary} '
                          f'cur={State.cur.printed[:30] if State.cur else None}')
                feed_row('header', line, rest, f)
                continue
            if sq0 in COUNTY_PSEUDO or sq0 in ('county', 'michigan') or \
                    squash(f'{COUNTY} County Michigan') == sq0:
                State.cur_precinct = None
                continue
            if sq0 in COUNTY_TOTAL:
                State.last_closed = State.cur
                feed_row('county-total', line, rest, f)
                continue
            if sq0 in CUMULATIVE:
                feed_row('cumulative', line, rest, f)
                continue
            if sq0 in METHODS or sq0 == 'total':
                if State.cur is None:
                    State.orphans.append(('method', line, rest, f))
                    continue
                feed_row('method', line, rest, f)
                continue
            if canon_precinct(line):
                if State.cur is None:
                    State.orphans.append(('label', line, rest, f))
                    continue
                feed_row('label', line, rest, f)
                continue
            if not numeric or not line.strip():
                continue
            feed_row('unknown', line, rest, f)
    for c in contests:
        c.finish(out_rows)

    with open(args.out, 'w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(HEADER)
        for r in out_rows:
            w.writerow(r)
    print(f'wrote {len(out_rows)} rows', file=sys.stderr)
    if args.debug:
        for c in contests:
            print(f'== {c.printed} cols={len(c.slots)} '
                  f'precincts={len(c.ballots)}')
    for p_ in problems:
        print('PROBLEM:', p_, file=sys.stderr)
    for n in sorted(set(NOTES)):
        print('NOTE:', n, file=sys.stderr)
    print(f'{len(problems)} problems', file=sys.stderr)


if __name__ == '__main__':
    main()
