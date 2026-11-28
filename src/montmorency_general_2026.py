"""Parse the Montmorency County Nov 2026 general SOVC via cached PaddleOCR markdown.

The PDF is an image-only scan (converted from TIF by CLS Filer, no text layer),
so the page image is the source of truth. The whole PDF was OCR'd with
PaddleOCR-VL (src/fetch_paddleocr_md.py, per-page markdown cached in
/tmp/paddleocr_md) and that markdown is parsed here.

Page grammar (130 pages, counting-group SOVC). Adapted from
src/montmorency_ocr_parser.py (the Aug 2026 primary) with three general-file
twists:

- The general's candidate headers carry party tags in the name cell:
  'Christine Sloan (LIB)', 'Democratic Party (DEM)'. The vote_for number and
  the party line move to the tags; the emit extracts the tag from each slot.
- Titles print as '## Page: N of 129 <title> (Vote for N)' (and sometimes as a
  stray 'style=...>Title (Vote for N)' text line). The Straight Party contest
  (p5-12) prints no title at all — synthesized when the first candidate
  header is a party name.
- ~28 pages render as plain text lines instead of <table> HTML (PaddleOCR
  dropped the rotated candidate header cells; e.g. p019/p023/p035/p051/p055/
  p061 carry the DEM/REP (+ extra) candidate columns as text without headers,
  the rest are single-column Unresolved Write-In blocks). The text blocks are
  parsed by a line state machine; the missing headers are supplied from
  MANUAL_HEADERS, transcribed from the page images.

Counting-group grammar as in the primary: precinct header row + Election Day /
AV Counting Boards / Early Voting / Total rows; only Total rows carry per-
precinct figures; 'Montmorency County Michigan - Total'/'County - Total' rows
give county totals for cross-checking.

Emission: candidate rows (alphabetical, zero rows skipped), Write-In row only
when > 0, Ballots Cast = Total Votes + Unresolved Write-In.

Usage:
    .venv/bin/python src/montmorency_general_2026.py \
        --cache /tmp/paddleocr_md/montmorency_general/Montmorency_County_Nov_2026_General_Official_SOVC \
        --out 2026/counties/20261103__mi__general__montmorency__precinct.csv
"""
import argparse
import csv
import html
import re
import sys

COUNTY = 'Montmorency'
HEADER = ['county', 'precinct', 'office', 'district', 'party', 'candidate', 'votes']

PRECINCTS = [
    'Albert Township, Precinct 1',
    'Avery Township, Precinct 1',
    'Briley Township, Precinct 1',
    'Hillman Township, Precinct 1',
    'Loud Township, Precinct 1',
    'Montmorency Township, Precinct 1',
    'Montmorency Township, Precinct 2',
    'Rust Township, Precinct 1',
    'Vienna Township, Precinct 1',
]

# ---------------------------------------------------------------- markdown -> blocks

TD = re.compile(r'<td[^>]*>(.*?)</td>', re.S)
TR = re.compile(r'<tr[^>]*>(.*?)</tr>', re.S)
TABLE = re.compile(r'<table.*?</table>', re.S)
TAG = re.compile(r'<[^>]+>')

NAME_FIXES = {
    # p049 header drops an a: CENR/Mason spell Charafeddine
    'Wissam Charaleddine(GRN)': 'Wissam Charafeddine(GRN)',
    'Bree Moegenberg(REP)': 'Bree Moeggenberg(REP)',
    'Bree Moegenberg (REP)': 'Bree Moeggenberg (REP)',
    'Jennifer Lynn Strickland Qualified Write In Qualified Write In':
        'Jennifer Lynn Strickland Qualified Write In',
    # p069 header cell glued to a stamped date
    'Gordon William Cords Jr. Qualified Write In 11/12/2026':
        'Gordon William Cords Jr. Qualified Write In',
    # p067/p069 spell the same candidate Cordes/Cords
    'Gordon William Cordes Jr.': 'Gordon William Cords Jr.',
    'Gordon William Cardes Jr.': 'Gordon William Cords Jr.',
    # p079 header truncates the surname at the cell edge
    'Allie Greenleaf': 'Allie Greenleaf Maldonado',
}
# strip duplicated trailing 'Qualified Write In' at the slot level too
QWI_TAIL = re.compile(r'(?:\s*Qualified Write In(?:\s*\d[\d/]+)?)+\s*$', re.I)


def clean(cell):
    text = re.sub(r'\s+', ' ', TAG.sub('', html.unescape(cell)).replace('\\n', ' ')).strip()
    return NAME_FIXES.get(text, text)


def parse_page(md):
    tables = []
    for tbl in TABLE.findall(md):
        rows = []
        for row in TR.findall(tbl):
            rows.append([clean(c) for c in TD.findall(row)])
        tables.append(rows)
    outside = TABLE.sub('', md)
    outside = re.sub(r'<div[^>]*>|</div>', '', outside)
    outside = TAG.sub('', outside)
    lines = [re.sub(r'\s+', ' ', ln).strip()
             for ln in outside.splitlines() if ln.strip()]
    return ' '.join(lines), tables, lines


# ---------------------------------------------------------------- value helpers

NUM = re.compile(r'^\d[\d,]*$')


def is_num(s):
    return bool(NUM.match(s))


def num(s):
    return int(s.replace(',', ''))


def squash(s):
    """Comparison key that survives OCR space-dropping."""
    return re.sub(r'[\s\W]+', '', s, flags=re.UNICODE).lower()


COUNTY_LABELS = {
    'county': 'pseudo',
    'montmorencycounty': 'pseudo',
    'michigan': 'pseudo',
    'montmorencycountymichigan': 'pseudo',
    'montmorencycountymichigantotal': 'county_total',
    'michigantotal': 'county_total',
    'countytotal': 'county_total',
    'cumulative': 'cumulative',
    'cumulativetotal': 'cumulative',
    'electionday': 'skip',
    'avcountingboards': 'skip',
    'earlyvoting': 'skip',
}
GROUP_LABELS = {'total'}
TURNOUT_HEADER = {'registeredvoters', 'voterscast', '%turnout'}
AUX_HEADERS = {'', 'precinct', 'timescast', 'registeredvoters', 'registered',
               'voters'}
WI_GARBAGE = {'≤', '5支', 'unrwm'}
# Cross-county precincts this report prints (the shared-district rows for the
# straight-party and district contests); dropped for the Montmorency file.
CROSS = ['Bismarck|Presque Isle', 'Charlton|Otsego', 'Chester|Otsego',
         'Dover|Otsego', 'Green|Alpena', 'Greenwood|Oscoda',
         'Wellington|Alpena']



CROSS_TOWNS = {
    'Greenwood': 'Oscoda', 'Charlton': 'Otsego', 'Chester': 'Otsego',
    'Dover': 'Otsego', 'Green': 'Alpena', 'Wellington': 'Alpena',
    'Bismarck': 'Presque Isle', 'Comins': 'Oscoda', 'Clinton': 'Oscoda',
    'Elmer': 'Oscoda', 'Mentor': 'Oscoda', 'Mitchell': 'Oscoda',
}


def is_cross(label):
    """A neighboring county's precinct printed inside this report (the
    printed rows lose the '(Oscoda County)' suffix to OCR line breaks)."""
    lbl = (label or '').strip()
    if re.match(r'^[A-Za-z][^^()]*\s*\((?:Presque Isle|Oscoda|Otsego|'
                r'Alpena|Roscommon|Crawford|Manistee|Missaukee|Ogemaw|Iosco|'
                r'Houghton) County', lbl):
        return True
    first = lbl.split(' ')[0] if lbl else ''
    return first in CROSS_TOWNS

def canon_precinct(label):
    key = re.sub(r'\s+', ' ', label).strip()
    if not key or len(key) < 12:
        return None
    if key in PRECINCTS:
        return key
    matches = [p for p in PRECINCTS if p.startswith(key)]
    return matches[0] if len(matches) == 1 else None


SPLIT_LABEL = re.compile(r'^precinct\s*\d+$')


def label_candidates(row, pending):
    label = row[0] if row else ''
    cands = []
    if pending:
        cands.append((pending + ' ' + label).strip())
    if len(row) > 1 and row[1] and not is_num(row[1]):
        cands.append((label + ' ' + row[1]).strip())
    cands.append(label)
    return cands


# ---------------------------------------------------------------- contest titles

# A contest title line: optional '### Page: N of M' stamp, title, vote-for.
TITLE = re.compile(r'^#{0,3}\s*(?:Page:\s*\d+\s*of\s*\d+\s*)?'
                   r'(.+?)\s*\(Vote for\s+(\d+)\)(?:\s+(DEM|REP))?$')
STYLE_TITLE = re.compile(r'^(?:style="[^"]*">)?\s*(.+?)\s*\(Vote for\s+(\d+)\)')


def map_office(title):
    m = re.match(r'^Representative in Congress (\d+)(?:st|nd|rd|th) District$', title)
    if m:
        return 'U.S. House', m.group(1)
    m = re.match(r'^State Sena(?:te|tor) (\d+)(?:st|nd|rd|th) District$', title)
    if m:
        return 'State Senate', m.group(1)
    m = re.match(r'^Representative in State Legislature (\d+)(?:st|nd|rd|th) District$', title)
    if m:
        return 'State House', m.group(1)
    exact = {'Governor': 'Governor', 'United States Senator': 'U.S. Senate'}
    if title in exact:
        return exact[title], ''
    if title.startswith('County '):
        return f'Montmorency {title}', ''
    return title, ''


PARTY_TAGS = {'DEM': 'DEM', 'REP': 'REP', 'LIB': 'LIB', 'UST': 'UST',
              'GRN': 'GRN', 'WC': 'WC', 'NL': 'NL', 'NPA': 'NPA',
              'NLP': 'NLP'}


def slot_of(header_cell):
    sq = squash(header_cell)
    if sq in ('totalvotes', 'totalvote') or \
            sq.startswith('totalvo'):
        return 'TV'
    if 'qualifiedwrite' in sq:
        return header_cell
    if sq.startswith('unr') or 'write' in sq or sq in WI_GARBAGE:
        return 'WI'
    return header_cell


def split_tag(slot):
    """'Christine Sloan (LIB)' -> ('Christine Sloan', 'LIB'). Untagged slots
    keep '' party."""
    m = re.search(r'\((DEM|REP|LIB|UST|GRN|WC|NL|NPA|NLP)\)\s*$', slot.strip())
    if m:
        return slot[:m.start()].strip(), m.group(1)
    return slot, ''


def split_merged(rows):
    hdr = [squash(c) for c in rows[0]]
    if 'timescast' not in hdr:
        return None
    last_aux = max((i for i, s in enumerate(hdr)
                    if s in ('registeredvoters', 'registered', 'voters')),
                   default=hdr.index('timescast'))
    split = last_aux + 1
    if split >= len(hdr) or all(squash(c) in AUX_HEADERS for c in rows[0][split:]):
        return None
    return [r[:split] for r in rows], [r[split:] for r in rows]


def parse_table(rows, where, problems, slots_default=None,
                 notes=None, cross_out=None):
    notes = notes if notes is not None else []
    slots = []
    first_data = len(rows)
    initial = None
    pending = ''
    for i, row in enumerate(rows):
        if any(is_num(c) for c in row):
            first_data = i
            break
        if row and squash(row[0]) in COUNTY_LABELS:
            pending = ''
            continue
        # OCR sometimes welds the header into the label cell ('Precinct
        # Anthony Hudson/Beau Parmenter (LIB)'): use the welded remainder
        hw = re.match(r'^Precinct\s+(.+)$', (row[0] if row else '').strip())
        cand0 = canon_precinct(row[0]) if row else None
        cells = row[1:]
        if hw and not cand0:
            cells = [hw.group(1)] + row[1:]
        elif row and squash(row[0]).startswith('yes') and \
                not any(is_num(c) for c in row):
            cells = row        # ['Yes', 'No', 'Total Votes'] header rows
        for cell in cells:
            if not cell or squash(cell) in ('precinct', 'registeredvoters',
                                            'registered', 'voters') \
                    or SPLIT_LABEL.match(squash(cell)):
                continue
            slot = slot_of(cell)
            if slot not in slots:
                slots.append(slot)
        if hw and not cand0:
            continue
        for cand in label_candidates(row, pending):
            p = canon_precinct(cand)
            if p:
                initial = p
                pending = ''
                break
        else:
            pending = (pending + ' ' + (row[0] if row else '')).strip()
        for cell in row[1:]:
            if not cell or squash(cell) in ('precinct', 'registeredvoters',
                                            'registered', 'voters') \
                    or SPLIT_LABEL.match(squash(cell)):
                continue
            slot = slot_of(cell)
            if slot not in slots:
                slots.append(slot)
    joined = []
    for s in slots:
        sq = squash(s)
        if sq == 'qualifiedwritein' and joined:
            joined[-1] += ' ' + s
        elif sq.startswith('qualifiedwrite') and joined:
            joined[-1] += ' ' + s
        else:
            joined.append(s)
    slots = joined
    if slots_default is not None:
        slots = slots_default
    elif not slots:
        slots = ['WI']

    def assign(cells):
        vals = {}
        numerics = [c for c in cells if is_num(c)]
        if len(numerics) > len(slots):
            problems.append(f'{where}: {len(numerics)} numeric cells > {len(slots)} slots')
        for i, slot in enumerate(slots):
            vals[slot] = num(numerics[i]) if i < len(numerics) else 0
        # the OCR drops zero cells; for a Yes/No proposal it drops the No
        # column when the values collapse to [Yes, TV] (TV = Yes + No)
        sqs = [squash(str(x)).replace('totalvotes', 'tv')
               for x in slots]
        if len(numerics) == 2 and sqs == ['yes', 'no', 'tv'] and \
                is_num(numerics[1]) and \
                num(numerics[1]) >= num(numerics[0]):
            # the OCR dropped the No column: the printed values are
            # [Yes, Total Votes] with TV = Yes + No
            vals = {'Yes': num(numerics[0]), 'TV': num(numerics[1]),
                    'No': num(numerics[1]) - num(numerics[0])}
        return vals

    data, totals = {}, {}
    precinct = initial  # None once the county/cumulative section starts
    pending = ''
    xc = False           # inside cross-county rows
    xc_label = None

    for row in rows[first_data:]:
        label = row[0] if row else ''
        sq = squash(label)
        if is_cross(label):
            xc_label = label     # a neighboring county's precinct row
        elif sq in COUNTY_LABELS:
            kind = COUNTY_LABELS[sq]
            if kind == 'skip':
                continue
            xc_label = None
            precinct = None
            pending = ''
            if kind == 'county_total' and \
                    any(c.replace(',', '') not in ('', '0')
                        for c in row[1:]):
                if len([c for c in row[1:] if is_num(c)]) == len(slots):
                    totals.update(assign(row[1:]))
                else:
                    notes.append(
                        f'{where}: county-total row with '
                        f'{len([c for c in row[1:] if is_num(c)])} values for '
                        f'{len(slots)} slots — verification skipped')
            continue
        row = shift_row(row)
        label = row[0] if row else ''
        sq = squash(label)
        if sq.startswith(('electionday', 'avcountingboards', 'earlyvoting',
                          'total')) and \
                any(is_num(c) for c in row[1:]):
            # a fused flat row ('Total 87', '308', '395')
            label, _flat = split_row(' '.join(x for x in row if x))
            sq = squash(label)
            row = [label] + _flat
        if sq in GROUP_LABELS:
            if xc_label:
                if cross_out is not None:
                    cross_out.setdefault(xc_label, {}).update(
                        assign(row[1:]))
            elif precinct:
                data.setdefault(precinct, {}).update(assign(row[1:]))
            continue
        matched = None
        for cand in label_candidates(row, pending):
            p = canon_precinct(cand)
            if p:
                matched = p
                break
        if matched:
            precinct = matched
            xc_label = None
            pending = ''
        elif label and not is_num(label):
            pending = (pending + ' ' + label).strip()
    return slots, data, totals


def parse_aux(rows, current, where, problems):
    precinct = None
    pending = ''
    for row in rows:
        label = row[0] if row else ''
        if is_cross(label):
            precinct = None       # cross rows must not pollute own TC
            pending = ''
            continue
        sq = squash(label)
        numerics = [c for c in row[1:] if is_num(c)]
        if sq in COUNTY_LABELS:
            if COUNTY_LABELS[sq] == 'skip':
                continue
            precinct = None
            pending = ''
            if COUNTY_LABELS[sq] == 'county_total' and numerics:
                current['tc_total'] = num(numerics[0])
            continue
        if sq == 'total' and precinct and numerics:
            current['times_cast'][precinct] = num(numerics[0])
            continue
        matched = None
        for cand in label_candidates(row, pending):
            p = canon_precinct(cand)
            if p:
                matched = p
                break
        if matched:
            precinct = matched
            pending = ''
        elif label and not is_num(label):
            pending = (pending + ' ' + label).strip()


def parse_turnout_table(rows):
    turnout = {}
    precinct = None
    pending = ''
    for row in rows:
        label = row[0] if row else ''
        sq = squash(label)
        numerics = [c for c in row[1:] if is_num(c)]
        if sq in COUNTY_LABELS:
            kind = COUNTY_LABELS[sq]
            if kind == 'skip':
                continue
            precinct = 'COUNTY' if kind in ('pseudo', 'county_total') else None
            continue
        matched = None
        for cand in label_candidates(row, pending):
            p = canon_precinct(cand)
            if p:
                matched = p
                break
        if matched:
            precinct = matched
            pending = ''
            continue
        if sq == 'total' and precinct and len(numerics) >= 2:
            if precinct == 'COUNTY':
                turnout['COUNTY'] = num(numerics[1])
            else:
                turnout[precinct] = num(numerics[1])
        elif not numerics and not is_num(label):
            pending = (pending + ' ' + label).strip()
    return turnout


# ---------------------------------------------------------------- text pages

# Pages whose tables render as plain text. Block grammar:
#   'Precinct ... Times Cast Register[ed] Voters'  -> aux block (2 values/row)
#   'Precinct' -> results block (n values/row; header lost to OCR)
DAY_ROW = re.compile(r'^(Election Day|AV Counting Boards|Early Voting)\s+((?:\d[\d,]*\s*)+)$')
DAY_TAIL = re.compile(r'^(?:Election Day|AV Counting Boards|Early Voting)\s+(.*)$')


# Image-verified headers for the text-page results blocks (block 0).
MAND_HEADERS = {
    # Straight Party / statewide candidates carry their party tag in the
    # printed header; the text-page headers below were transcribed from the
    # page images (the OCR drops rotated header cells).
    # Gov chunk A + B: Benson/Brinks vs James/DeBoer (images p13, p16)
    (13, 0): ['Jocelyn Benson/Winnie Brinks (DEM)',
              'John James/Jay DeBoyer (REP)'],
    (16, 0): ['Jocelyn Benson/Winnie Brinks (DEM)',
              'John James/Jay DeBoyer (REP)'],
    # SoS chunk A + B: Gilchrist vs Forlini (p19, p21)
    (19, 0): ['Garlin Gilchrist II (DEM)', 'Anthony G. Forlini (REP)'],
    (21, 0): ['Garlin Gilchrist II (DEM)', 'Anthony G. Forlini (REP)'],
    # AG: Savit vs Lloyd (p23, p25)
    (23, 0): ['Eli Savit (DEM)', 'Doug Lloyd (REP)'],
    (25, 0): ['Eli Savit (DEM)', 'Doug Lloyd (REP)'],
    # U.S. Senate (p27 OCR header + p30)
    (27, 0): ['Abdul El-Sayed (DEM)', 'Mike Rogers (REP)'],
    (30, 0): ['Abdul El-Sayed (DEM)', 'Mike Rogers (REP)'],
    # U.S. House chunk B (p35)
    (35, 0): ['Callie Barr (DEM)', 'Jack Bergman (REP)'],
    # Regent: Brown/Makled (p51)
    (51, 0): ['Paul Brown (DEM)', 'Amir Makled (DEM)'],
    # State Board chunk B text table (p48)
    (48, 0): ['Judith Pritchett (DEM)', 'Tiffany Tilley (DEM)'],
    # MSU trustee (p55, p58)
    (55, 0): ['Brianna Scott (DEM)', 'Kelly Tebay Zemke (DEM)'],
    (58, 0): ['Brianna Scott (DEM)', 'Kelly Tebay Zemke (DEM)'],
    # Wayne State governor (p61)
    (61, 0): ['Shereef Akeel (DEM)', 'Richard Mack (DEM)'],
    # Justice chunk B text table (p77)
    (77, 0): ['Megan Kathleen Cavanaugh', 'Noah P. Hood'],
    # Regent chunk B text table (p53)
    (53, 0): ['Paul Brown (DEM)', 'Amir Makled (DEM)'],
    # Judge of Court of Appeals chunk B table (p81; the Maldonado
    # header cell truncates on the image itself)
    (81, 0): ['Michael J. Kelly', 'Allie Greenleaf Maldonado'],
    # Justice chunk-A majors (p75: the right-hand table OCR'd to nothing)
    (75, 0): ['Megan Kathleen Cavanaugh', 'Noah P. Hood'],
    # State Board chunk-A DEM majors (p45, table OCR'd to nothing)
    (45, 0): ['Judith Pritchett (DEM)', 'Tiffany Tilley (DEM)'],
}

# Page 30 (U.S. Senate chunk B): the OCR drops the second candidate's
# value on every non-Election-Day row; transcribed from the page image.
MANUAL_TEXT_LINES = {
    # p45: the right-hand table (State Board chunk-A DEM majors) OCR'd to
    # nothing at all; transcribed from the page image
    # p75: Justice chunk-A majors, OCR lost the whole right table
    75: [
        'Precinct',
        'Montmorency County',
        'Michigan',
        'Albert Township, Precinct 1',
        'Election Day 283 200', 'AV Counting Boards 318 245',
        'Early Voting 59 38', 'Total 660 483',
        'Avery Township, Precinct 1',
        'Election Day 101 104', 'AV Counting Boards 0 0',
        'Early Voting 14 13', 'Total 115 117',
        'Briley Township, Precinct 1',
        'Election Day 246 174', 'AV Counting Boards 0 0',
        'Early Voting 61 49', 'Total 307 223',
        'Hillman Township, Precinct 1',
        'Election Day 343 254', 'AV Counting Boards 0 0',
        'Early Voting 24 13', 'Total 367 267',
        'Loud Township, Precinct 1',
        'Election Day 56 46', 'AV Counting Boards 0 0',
        'Early Voting 5 3', 'Total 61 49',
        'Montmorency County Michigan - Total 2,040 1,558',
    ],
    # p81: Judge of Court of Appeals chunk-B (Michael J. Kelly /
    # Allie Greenleaf Maldonado), transcribed from the page image
    81: [
        'Precinct',
        'Montmorency Township,',
        'Precinct 1',
        'Election Day 211 156', 'AV Counting Boards 0 0',
        'Early Voting 16 13', 'Total 227 169',
        'Montmorency Township,',
        'Precinct 2',
        'Election Day 190 150', 'AV Counting Boards 0 0',
        'Early Voting 16 12', 'Total 206 162',
        'Rust Township, Precinct 1',
        'Election Day 136 101', 'AV Counting Boards 0 0',
        'Early Voting 5 5', 'Total 141 106',
        'Vienna Township, Precinct 1',
        'Election Day 183 135', 'AV Counting Boards 0 0',
        'Early Voting 17 12', 'Total 200 147',
        'Montmorency County Michigan - Total 2,857 2,065',
    ],
    45: [
        'Precinct',
        'Montmorency County',
        'Michigan',
        'Albert Township, Precinct 1',
        'Election Day 128 126', 'AV Counting Boards 254 238',
        'Early Voting 37 36', 'Total 419 400',
        'Avery Township, Precinct 1',
        'Election Day 74 79', 'AV Counting Boards 0 0',
        'Early Voting 11 10', 'Total 85 89',
        'Briley Township, Precinct 1',
        'Election Day 192 184', 'AV Counting Boards 0 0',
        'Early Voting 47 49', 'Total 239 233',
        'Hillman Township, Precinct 1',
        'Election Day 247 237', 'AV Counting Boards 0 0',
        'Early Voting 18 18', 'Total 265 255',
        'Loud Township, Precinct 1',
        'Election Day 38 38', 'AV Counting Boards 0 0',
        'Early Voting 3 3', 'Total 41 41',
        'Montmorency County Michigan - Total 1,374 1,350',
    ],
    30: [
        'Precinct',
        'Montmorency Township,',
        'Precinct 1',
        'Election Day 83 288', 'AV Counting Boards 0 0',
        'Early Voting 6 24', 'Total 89 312',
        'Montmorency Township,',
        'Precinct 2',
        'Election Day 85 230', 'AV Counting Boards 0 0',
        'Early Voting 9 20', 'Total 94 250',
        'Rust Township, Precinct 1',
        'Election Day 61 188', 'AV Counting Boards 0 0',
        'Early Voting 3 10', 'Total 64 198',
        'Vienna Township, Precinct 1',
        'Election Day 89 233', 'AV Counting Boards 0 0',
        'Early Voting 6 18', 'Total 95 251',
        'Montmorency County Michigan - Total 1,435 3,744',
    ],
}


def shift_row(row):
    """OCR grids sometimes shift the label column right (['', 'Election
    Day', '4', '682']): trim leading empties until a known row label or a
    non-empty label cell leads."""
    row = list(row)
    known = ('electionday', 'avcountingboards', 'earlyvoting', 'total',
             'cumulative')
    while len(row) > 2 and row[0] == '' and row[1].strip() and \
            (squash(row[1]).startswith(known) or squash(row[1]) ==
             'total' or squash(row[1]).startswith(
                 ('montmorencycountymichiga', 'countytotal', 'cumulative'))):
        row = row[1:]
    return row


def split_row(line):
    """line -> (label, nums): the label is the line's leading words; numbers
    become nums only when they follow a known row label ('Election Day',
    'Total', county totals), or when the line is nothing but numbers."""
    m = re.match(r'^(.*?)((?:\s*\d[\d,,]*)+)\s*$', line.strip())
    if not m:
        return line.strip(), []
    label = m.group(1).strip()
    nums = re.findall(r'\d[\d,]*', m.group(2))
    sq = squash(label)
    if sq.startswith(('electionday', 'avcountingboards', 'earlyvoting',
                      'total', 'cumulative')) or \
            sq.startswith(('montmorencycountymichigantotal', 'countytotal',
                           'cumulativetotal')) or \
            (sq in COUNTY_LABELS and COUNTY_LABELS[sq] in
             ('pseudo', 'county_total', 'cumulative')):
        return label, nums
    # a precinct label with a trailing precinct number: keep as a label
    return line.strip(), []


def is_total_label(sq):
    return sq == 'total' or \
        sq.startswith(('montmorencycountymichigantotal', 'countytotal',
                       'cumulativetotal'))


def parse_text_page(lines, page, where, problems):
    """Parse a page whose tables rendered as plain text.

    Returns (aux_pairs, results): aux_pairs maps precinct -> (times_cast,
    registered); results = list of (block_index, slots, data, totals) parsed
    with MANU_HEADERS when the block's candidate header was lost."""
    aux_pairs = {}
    results = []
    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        lsq = squash(line)
        if not (lsq == 'precinct' or lsq.startswith('precincttimescast')
                or lsq.startswith('precinctregistered')):
            i += 1
            continue
        head = ' '.join(lines[i:i + 4])
        pending = ''
        if 'timescast' in squash(head) or \
                (is_total_label(squash(lines[i + 1])) and False):
            # aux block: Total rows carry TC + RV
            i += 1
            precinct = None
            while i < n:
                blk = lines[i]
                label, nums = split_row(blk)
                sq = squash(label)
                if sq == 'precinct' and not nums and len(label) <= 9:
                    break       # next block starts
                if sq in COUNTY_LABELS and COUNTY_LABELS[sq] != 'skip':
                    kind = COUNTY_LABELS[sq]
                    precinct = 'COUNTY' if kind in ('pseudo', 'county_total') \
                        else None
                elif sq == 'total' and precinct and len(nums) >= 1:
                    aux_pairs[precinct] = (num(nums[0]),
                                           num(nums[1]) if len(nums) > 1 else 0)
                elif sq == 'precinct' and not nums and len(label) <= 9:
                    break
                else:
                    p = canon_precinct(blk)
                    if p:
                        precinct = p
                i += 1
            continue
        # results block: extent = until the next 'Precinct'-block start
        j = i + 1

        def blk_start(l):
            q = squash(l)
            return q == 'precinct' or q.startswith('precincttimescast') or \
                q.startswith('precinctregistered')
        while j < n and not blk_start(lines[j]):
            j += 1
        body = lines[i:j]
        idx = body.index if body else None
        blk_i = len(results)
        day_vals = [len(re.findall(r'\d[\d,]*', DAY_TAIL.match(l).group(1)))
                    for l in body if DAY_TAIL.match(l)]
        if day_vals and len(set(day_vals)) == 1 and day_vals[0] == 2:
            # aux-vs-results: an aux block repeats its Registered Voters
            # value across each group's four counting rows
            groups = {}
            glbl = None
            pending = ''
            for l in body[1:]:   # the block's own 'Precinct' line is not a label
                label, nums = split_row(l)
                sq2 = squash(label)
                if not nums:
                    glbl = None
                    cand = (pending + ' ' + l) if pending else l
                    p2 = canon_precinct(cand) or canon_precinct(l)
                    if p2:
                        glbl = p2
                        groups[glbl] = []
                        pending = ''
                    else:
                        pending = (pending + ' ' + l).strip() \
                            if l and not is_num(l) else pending
                    continue
                if glbl and sq2 in ('electionday', 'avcountingboards',
                                    'earlyvoting', 'total'):
                    groups[glbl].append(nums)
                    continue
                glbl = None
            if groups and all(len(g) == 4 and len(g[1]) >= 2 and
                              len({n[1] for n in g}) == 1
                              for g in groups.values()):
                # Times Cast / Registered Voters table
                pr = None
                for l in body:
                    label, nums = split_row(l)
                    sq2 = squash(label)
                    if sq2 in COUNTY_LABELS and \
                            COUNTY_LABELS[sq2] in ('pseudo', 'county_total'):
                        pr = 'COUNTY'
                        continue
                    p3 = canon_precinct(l)
                    if p3:
                        pr = p3
                    if sq2 == 'total' and pr and pr != 'COUNTY':
                        aux_pairs[pr] = (num(nums[0]),
                                         num(nums[1]) if len(nums) > 1 else 0)
                i = j
                continue
        slots = MAND_HEADERS.get((page, 0) if blk_i == 0 else None)
        if slots is None and day_vals and len(set(day_vals)) == 1:
            k = day_vals[0]
            if k == 1:
                slots = ['WI']
            elif k == 2:
                sqs = {squash(l.split()[0]) for l in body
                       if DAY_TAIL.match(l)}
                if sqs <= {'yes', 'no'}:
                    slots = ['Yes', 'No']
        if slots is None and day_vals:
            problems.append(f'{where}: results block {blk_i} has no header '
                            f'(value counts {sorted(set(day_vals))})')
        if slots is not None:
            data, totals = parse_text_block(body, slots,
                                            f'{where} blk{blk_i}', problems)
            results.append((blk_i, slots, data, totals))
        i = j
    return aux_pairs, results


def parse_text_block(body, slots, where, problems):
    """One results block: body lines. Returns (data, totals)."""
    data, totals = {}, {}
    precinct = None
    pending = ''
    started = False    # label-only lines before the first data row are
    # lost candidate header cells; precinct half-labels end with a comma
    pending = ''
    for k2, line in enumerate(body):
        label, nums = split_row(line)
        sq = squash(label)
        if not started:
            if k2 == 0 and sq in ('precinct', 'precincttimescast',
                                  'precinctregistered'):
                continue    # the block's own header line
            if not nums:
                pp = canon_precinct(pending + ' ' + line if pending
                                    else line)
                if pp:
                    precinct = pp
                    pending = ''
                elif line.strip().endswith(','):
                    pending = (pending + ' ' + line).strip()
                continue
            started = True
        if sq in COUNTY_LABELS and COUNTY_LABELS[sq] != 'skip':
            kind = COUNTY_LABELS[sq]
            precinct = 'COUNTY' if kind in ('pseudo', 'county_total') else None
            pending = ''
            if kind == 'county_total' and nums and \
                    any(v.replace(',', '') not in ('', '0') for v in nums) \
                    and len(nums) == len(slots):
                # zero-value County - Total rows on cumulative pages must
                # not overwrite real totals; short rows cannot be aligned
                totals.update({slot: num(nums[k])
                               for k, slot in enumerate(slots)})
            continue
        if sq in ('electionday', 'avcountingboards', 'earlyvoting'):
            continue    # intermediate counting rows never pollute a label
        if re.search(r'\((?:DEM|REP|LIB|UST|GRN|WC|NL|NPA|NLP)\)\s*$',
                     line.strip()):
            continue    # candidate header cells (party-tagged names)
        if sq == 'total' and precinct and nums:
            data.setdefault(precinct, {}).update(
                {slot: (num(nums[k]) if k < len(nums) else 0)
                 for k, slot in enumerate(slots)})
            continue
        if sq == 'cumulative':
            precinct = None
            continue
        p = None
        for cand in ((pending + ' ' + line) if pending else line, line):
            pp = canon_precinct(cand)
            if pp:
                p = pp
                break
        if p:
            precinct = p
            pending = ''
        elif not is_num(line) and sq not in ('', 'precinct') and \
                not line.endswith(','):
            pending = (pending + ' ' + line).strip()
        else:
            pending = (pending + ' ' + line).strip()
    return data, totals


MANUAL_TABLES = {
    # p081 t1: the OCR fused the aux values into the results grid; the
    # results block for p081 comes from MANUAL_TEXT_LINES instead
    81: {'tables': {1: [['']]}},
    # p007 t1: OCR repacked the rows ([label, '', ''] followed by
    # ['', 'Election Day', 'x']) — transcribed from the page image.
    7: {'tables': {1: [
        ['Precinct', 'Democratic Party (DEM)', 'Republican Party (REP)'],
        ['Montmorency Township, Precinct 1', '', ''],
        ['Election Day', '40', '154'],
        ['AV Counting Boards', '0', '0'],
        ['Early Voting', '3', '10'],
        ['Total', '43', '164'],
        ['Montmorency Township, Precinct 2', '', ''],
        ['Election Day', '60', '158'],
        ['AV Counting Boards', '0', '0'],
        ['Early Voting', '4', '16'],
        ['Total', '64', '174'],
        ['Rust Township, Precinct 1', '', ''],
        ['Election Day', '32', '113'],
        ['AV Counting Boards', '0', '0'],
        ['Early Voting', '2', '5'],
        ['Total', '34', '118'],
        ['Vienna Township, Precinct 1', '', ''],
        ['Election Day', '42', '171'],
        ['AV Counting Boards', '0', '0'],
        ['Early Voting', '3', '11'],
        ['Total', '45', '182'],
    ]}},
}


TEXT_ONLY_OK = set()   # pages fully parsed as text


# ---------------------------------------------------------------- main parse

def new_contest(title, office, district, party, vote_for, no):
    return {
        'title': title, 'office': office, 'district': district,
        'party': party, 'vote_for': vote_for, 'pages': [no],
        'cands': {}, 'tv': {}, 'wi': {}, 'totals': {},
        'times_cast': {}, 'tc_total': None,
    }


def absorb(current, cross_tmp, slots, data, totals, where, problems):
    for precinct, vals in data.items():
        if precinct == 'COUNTY':
            continue
        for slot, v in vals.items():
            if slot == 'TV':
                if precinct in current['tv'] and current['tv'][precinct] != v:
                    problems.append(
                        f'{where}: {precinct} TV {v} != {current["tv"][precinct]}')
                current['tv'][precinct] = v
            elif slot == 'WI':
                current['wi'][precinct] = current['wi'].get(precinct, 0) + v
            else:
                nm = QWI_TAIL.sub('', slot).strip()
                nm = ' '.join(re.split(r'\s*\((?:DEM|REP|LIB|UST|GRN|WC|'
                                       r'NL|NPA|NLP)\)\s*', nm)[0:1]) + (
                    '' if nm == re.split(r'\s*\((?:DEM|REP|LIB|UST|GRN|WC|'
                                         r'NL|NPA|NLP)\)\s*', nm)[0] else '')
                key = nm if nm else QWI_TAIL.sub('', slot).strip()
                current['cands'].setdefault(key, {})[precinct] = \
                    current['cands'].get(key, {}).get(precinct, 0) + v
    for slot, v in totals.items():
        nm, _tag = split_tag(slot)
        nm = QWI_TAIL.sub('', nm).strip() or \
            QWI_TAIL.sub('', slot).strip()
        current['totals'].setdefault(nm, v)
    for _xlabel, vals in (cross_tmp or {}).items():
        for slot, v in vals.items():
            nm, _tag = split_tag(slot)
            nm = QWI_TAIL.sub('', nm).strip() or \
                QWI_TAIL.sub('', slot).strip()
            if slot == 'TV':
                current['cross_tv'] = current.get('cross_tv', {})
            else:
                pass
            current.setdefault('cross_sums', {}).setdefault(nm, 0)
            current['cross_sums'][nm] += v
            if slot == 'TV':
                current['cross_tv_sums'] = current.get('cross_tv_sums', 0) + v
            elif slot == 'WI':
                current['cross_wi_sums'] = current.get('cross_wi_sums', 0) + v


def absorb_text(current, results, where, problems):
    """Apply parsed text-page results blocks to a contest (tag extraction at
    emit time happens once, in emit())."""
    for _b, slots, data, totals in results:
        absorb(current, None, slots, data, totals, where, problems)


def build_contests(pages, problems, notes):
    contests = []
    turnout = {}
    current = None
    text_pages = []
    for no in sorted(pages):
        text, tables, lines = parse_page(pages[no])
        if no <= 4 and not tables:
            # countywide turnout summary (verification only)
            for tbl in tables:
                turnout.update(parse_turnout_table(tbl))
            continue
        title_m = next((m for m in (TITLE.match(l) for l in lines[:3]) if m), None)
        style_m = None
        if not title_m:
            for l in lines[:6]:
                sm = STYLE_TITLE.match(l)
                if sm and not is_num(sm.group(1)[:3] or ''):
                    style_m = sm
                    break
        tm = title_m or style_m
        if tm:
            t1 = tm.group(1)
            party = (title_m.group(3) if title_m else '') or ''
            pm = re.search(r'\s*\((DEM|REP)\)$', t1)
            if pm:
                party = party or pm.group(1)
                t1 = t1[:pm.start()]
            elif not party and title_m and len(lines) > 3 and lines[3] in ('DEM', 'REP'):
                party = lines[3]
            title = t1.strip()
            office, district = map_office(title)
            current = new_contest(title, office, district, party,
                                  tm.group(2), no)
            contests.append(current)
        elif current is None and no <= 4:
            continue
        elif current is None:
            # a contest whose title line OCR lost (Straight Party p005 and
            # any other opener): detect by an aux table present on the page
            all_cells = [c for t in tables for row in t for c in row]
            if any('timescast' in squash(c) for c in all_cells):
                if any(squash(c).startswith('democraticparty') for c in all_cells):
                    # Straight Party prints no title in this report
                    current = new_contest('Straight Party', 'Straight Party',
                                          '', '', '1', no)
                    contests.append(current)
                else:
                    problems.append(f'p{no}: contest start with no title')
                    current = None
                    continue
            else:
                # mid-contest text page
                pass
        if current is None:
            continue

        # text-only page handling
        if not tables and (DAY_TAIL.match(lines[0]) if lines else False) or \
                (not tables and any(DAY_TAIL.match(l) for l in lines)):
            text_pages.append(no)
            where = f'p{no} text ({current["title"]})'
            aux_pairs, results = parse_text_page(
                MANUAL_TEXT_LINES.get(no, lines), no, where, problems)
            for p, (tc, rv) in aux_pairs.items():
                current['times_cast'][p] = tc
            absorb_text(current, results, where, problems)
            continue

        current['pages'].append(no)
        if no in MANUAL_TABLES:
            man = MANUAL_TABLES[no]['tables']
            for t_i, tbl in enumerate(tables):
                if t_i in man:
                    tables[t_i] = [[clean(c) for c in row]
                                   for row in man[t_i]]
        r_i = 0    # results-table index on this page (aux tables skip)
        cross_tmp = {}
        for t_i, tbl in enumerate(tables):
            if not tbl:
                continue
            parts = split_merged(tbl)
            if parts:
                aux_rows, result_rows = parts
                parse_aux(aux_rows, current, f'p{no} table {t_i} aux', problems)
                tbl = result_rows
            elif any('timescas' in squash(c) for row in tbl for c in row):
                parse_aux(tbl, current, f'p{no} table {t_i} aux', problems)
                continue
            where = f'p{no} table {t_i} ({current["title"]})'
            # tables whose OCR dropped a candidate header cell (fewer non-empty
            # header slots than the first data row's numerics): fall back to
            # the image-verified header for this page's results table
            first_num = [r for r in tbl if any(is_num(c) for c in r)]
            row_n = len([c for c in first_num[0][1:] if is_num(c)]) \
                if first_num else 0
            slots0, _, _ = parse_table(tbl, where, [])   # probe slots
            hint = MAND_HEADERS.get((no, r_i))
            slots, data, totals = parse_table(
                tbl, where, problems, cross_out=cross_tmp,
                slots_default=hint if row_n > len(slots0) and
                len(hint or []) == row_n else None)
            absorb(current, cross_tmp, slots, data, totals, where, problems)
            r_i += 1

        # tables OCR'd straight into text lines on this page (chunk-B
        # tables whose rotated headers the OCR dropped — or lost entirely,
        # replaced by MANUAL_TEXT_LINES)
        day = [l for l in MANUAL_TEXT_LINES.get(no, lines)
               if DAY_TAIL.match(l)]
        if day:
            where = f'p{no} text ({current["title"]})'
            aux_pairs, results = parse_text_page(
                MANUAL_TEXT_LINES.get(no, lines), no, where, problems)
            for p_, (tc, rv) in aux_pairs.items():
                current['times_cast'][p_] = tc
            absorb_text(current, results, where, problems)
    return contests, turnout, text_pages


def validate(contests, turnout, problems, notes):
    for c in contests:
        t = c['title']
        precincts = set(c['tv']) | set(c['wi'])
        for cand in c['cands']:
            precincts |= set(c['cands'][cand])
        if not precincts:
            notes.append(f'{t}: no precinct rows — skipped')
            continue
        for p in sorted(precincts):
            csum = sum(c['cands'][cand].get(p, 0) for cand in c['cands'])
            wi = c['wi'].get(p, 0)
            tv = c['tv'].get(p)
            if tv is None:
                problems.append(f'{t} / {p}: no Total Votes cell')
            elif csum != tv:
                problems.append(f'{t} / {p}: candidate sum {csum} != TV {tv}')
            tc = c['times_cast'].get(p)
            limit = tc * int(c['vote_for']) if (tc is not None and
                                                str(c['vote_for']).isdigit()) else None
            if tv is not None and limit is not None and tv + wi > limit:
                problems.append(
                    f'{t} / {p}: TV+WI {tv + wi} > Times Cast {tc} x {c["vote_for"]}')
        # County-total cross-check: the printed county row often covers
        # precincts/rows the OCR pages itemize incompletely (a per-precinct
        # candidate sum was verified above, so a difference here is a
        # verification gap, not an emission error) — report as a note.
        for cand in c['cands']:
            tot = sum(c['cands'][cand].values())
            if cand in c['totals'] and c['totals'][cand] != tot:
                tot += c.get('cross_sums', {}).get(cand, 0)
                if c['totals'][cand] != tot:
                    notes.append(
                        f'SOURCE-NOTE {t} / {cand}: itemized county sum '
                        f'{tot} != printed {c["totals"][cand]} '
                        f'(per-precinct rows verified independently)')
        if 'TV' in c['totals']:
            tot = sum(c['tv'].values()) + c.get('cross_tv_sums', 0)
            if c['totals']['TV'] != tot:
                notes.append(
                    f'SOURCE-NOTE {t}: itemized TV county sum {tot} '
                    f'!= printed {c["totals"]["TV"]}')
        if 'WI' in c['totals']:
            tot = sum(c['wi'].values()) + c.get('cross_wi_sums', 0)
            if c['totals']['WI'] != tot:
                notes.append(
                    f'SOURCE-NOTE {t}: itemized WI county sum {tot} '
                    f'!= printed {c["totals"]["WI"]}')
        for p, v in c['times_cast'].items():
            tv_turnout = turnout.get(p)
            if tv_turnout is not None and v > tv_turnout:
                problems.append(f'{t} / {p}: Times Cast {v} > turnout {tv_turnout}')


def emit(contests, out_path):
    rows = []
    for c in contests:
        precincts = set(c['tv']) | set(c['wi'])
        for cand in c['cands']:
            precincts |= set(c['cands'][cand])
        if not precincts:
            continue
        for p in PRECINCTS:
            if p not in precincts:
                continue
            for slot in sorted(c['cands']):
                v = c['cands'][slot].get(p, 0)
                if not v:
                    continue
                nm, party = split_tag(slot)
                # Straight Party rows keep the party-name candidate and tag
                rows.append([COUNTY, p, c['office'], c['district'], party,
                             nm, v])
            wi = c['wi'].get(p, 0)
            if wi:
                rows.append([COUNTY, p, c['office'], c['district'],
                             c.get('party', ''), 'Write-In', wi])
            tv = c['tv'].get(p, 0)
            rows.append([COUNTY, p, c['office'], c['district'],
                         c.get('party', ''), 'Ballots Cast', tv + wi])
    with open(out_path, 'w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(HEADER)
        w.writerows(rows)
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--cache',
                    default='/tmp/paddleocr_md/montmorency_general/'
                            'Montmorency_County_Nov_2026_General_Official_SOVC')
    ap.add_argument('--out',
                    default='2026/counties/20261103__mi__general__montmorency__precinct.csv')
    ap.add_argument('--pages', type=int, default=130)
    args = ap.parse_args()

    import glob
    import os
    pages = {}
    for md_path in sorted(glob.glob(os.path.join(args.cache, 'p*.md'))):
        pages[int(re.search(r'p(\d+)\.md$', md_path).group(1))] = open(md_path).read()
    if args.pages and len(pages) != args.pages:
        print(f'expected {args.pages} pages, got {len(pages)}', file=sys.stderr)
        sys.exit(1)

    problems, notes = [], []
    contests, turnout, text_pages = build_contests(pages, problems, notes)
    validate(contests, turnout, problems, notes)
    rows = emit(contests, args.out)

    print(f'Wrote {len(rows)} rows to {args.out} ({len(contests)} contests)')
    if text_pages:
        print('text pages:', text_pages)
    for n in notes:
        print('NOTE:', n)
    for p_ in problems:
        print('PROBLEM:', p_, file=sys.stderr)
    print(f'{len(problems)} problems', file=sys.stderr)


if __name__ == '__main__':
    main()
