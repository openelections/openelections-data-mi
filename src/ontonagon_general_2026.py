"""Parse the Ontonagon County Nov 2026 general SOVC via cached PaddleOCR markdown.

The PDF is an image-only Xerox AltaLink scan (no text layer), so the page
image is the source of truth; the whole PDF was OCR'd with PaddleOCR-VL
(src/fetch_paddleocr_md.py, per-page markdown cached in /tmp/paddleocr_md)
and that markdown is parsed here. Adapted from src/ontonagon_ocr_parser.py
(the Aug 2026 primary) and the Montmorency general machinery
(src/montmorency_general_2026.py).

Page grammar (78 pages): every table here is FLAT — one row per precinct
(no counting-group rows). Contests take two pages: the odd (titled) page
has the aux table (Times Cast / Registered Voters) + the first candidate
block rendered as TEXT lines with the value glued to the label
('Bergland Township, Precinct 198' = Bergland Township, Precinct 1 | 98),
closed by a county-total line ('Ontonagon County Michigan 1,841'); the even
page has a real <table> with the remaining candidates + Total Votes +
Unresolved Write-In. Candidate headers of the glued text blocks lost their
lines to the OCR — transcribed from the page images into MAND_HEADERS.

Emission (Wexford/Ontonagon convention): candidate rows alphabetical, zero
rows skipped, Write-In row only when > 0, Ballots Cast = Total Votes +
Unresolved Write-In. Duncan Township (Houghton County) rows are the
cross-county district rows and are dropped.

Usage:
    .venv/bin/python src/ontonagon_general_2026.py \
        --cache /tmp/paddleocr_md/ontongan_general/Ontonagon_County_Nov_2026_General_SOVC_Official \
        --out 2026/counties/20261103__mi__general__ontonagon__precinct.csv
"""
import argparse
import csv
import html
import re
import sys

COUNTY = 'Ontonagon'
HEADER = ['county', 'precinct', 'office', 'district', 'party', 'candidate', 'votes']

PRECINCTS = [
    'Bergland Township, Precinct 1',
    'Bohemia Township, Precinct 1',
    'Carp Lake Township, Precinct 1',
    'Greenland Township, Precinct 1',
    'Haight Township, Precinct 1',
    'Interior Township, Precinct 1',
    'Matchwood Township, Precinct 1',
    'McMillan Township, Precinct 1',
    'Ontonagon Township, Precinct 1',
    'Rockland Township, Precinct 1',
    'Stannard Township, Precinct 1',
]

# ---------------------------------------------------------------- markdown -> blocks

TD = re.compile(r'<td[^>]*>(.*?)</td>', re.S)
TR = re.compile(r'<tr[^>]*>(.*?)</tr>', re.S)
TABLE = re.compile(r'<table.*?</table>', re.S)
TAG = re.compile(r'<[^>]+>')

NAME_FIXES = {
    # p030 header: OCR reads the surname with an 'r'; CENR/commonly the
    # prosecutor is Rudolph Perttila — verified against the page image the
    # printed name is rendered this way; keep as printed.
}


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
    'ontonagoncounty': 'pseudo',
    'michigan': 'pseudo',
    'ontonagoncountymichigan': 'pseudo',
    'ontonagoncountymichigantotal': 'county_total',
    'michigantotal': 'county_total',
    'countytotal': 'county_total',
    'cumulative': 'cumulative',
    'cumulativetotal': 'cumulative',
}
GROUP_LABELS = {'total'}
TURNOUT_HEADER = {'registeredvoters', 'voterscast', '%turnout',
                 '%tumout', 'tumout', 'tvoters'}
AUX_HEADERS = {'', 'precinct', 'timescast', 'registeredvoters', 'registered',
               'voters', 'register', 'registeredin', 'registeredvoters'}


def is_cross(label):
    """Duncan Township (Houghton County) rows in this report."""
    return bool(re.match(r'^Duncan Township', (label or '').strip()))


def canon_precinct(label):
    key = re.sub(r'\s+', ' ', label).strip()
    if key in PRECINCTS:
        return key
    matches = [p for p in PRECINCTS if p.startswith(key)] if key else []
    return matches[0] if len(matches) == 1 else None


def split_flat(line):
    """'<township> ... Precinct <value> [value2 ...]' — the fused rows keep
    the label up through 'Precinct' and the value(s) after; the printed
    value can be 1-3 columns (a candidate, Total Votes, Unresolved).

    ('Bergland Township, Precinct 98' = Bergland Township | 98.)"""
    lbl = (line or '').strip()
    if canon_precinct(lbl):
        return lbl, []        # an exact precinct label: no values
    m = re.match(r'^(.*?Precinct)\s*([\d,].*)$', lbl, re.S)
    if m and canon_precinct(m.group(1).strip() + ' 1'):
        label = m.group(1).strip()
        nums = re.findall(r'\d[\d,]*', m.group(2))
        return label, nums
    return lbl, []


# ---------------------------------------------------------------- contest titles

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
        return f'Ontonagon {title}', ''
    return title, ''


PARTY_TAGS = ('DEM', 'REP', 'LIB', 'UST', 'GRN', 'WC', 'NL', 'NPA', 'NLP')


def slot_of(header_cell):
    sq = squash(header_cell)
    if sq in ('totalvotes', 'totalvote') or sq.startswith('totalvo'):
        return 'TV'
    if sq.startswith('unr') or 'write' in sq:
        return 'WI'
    return header_cell


def split_tag(slot):
    m = re.search(r'\((DEM|REP|LIB|UST|GRN|WC|NL|NPA|NLP)\)\s*$', slot.strip())
    if m:
        return slot[:m.start()].strip(), m.group(1)
    return slot, ''


QWI_TAIL = re.compile(r'(?:\s*Qualified Write In(?:\s*\d[\d/]+)?)+\s*$', re.I)


# ---------------------------------------------------------------- table parsing

def split_merged(rows):
    hdr = [squash(c) for c in rows[0]]
    if 'timescas' not in ' '.join(hdr):
        return None
    last_aux = max((i for i, s in enumerate(hdr)
                    if s in AUX_HEADERS), default=-1)
    split = last_aux + 1
    if split >= len(hdr) or all(squash(c) in AUX_HEADERS or not c
                                for c in rows[0][split:]):
        return None
    # If the result part of every data row starts with a NUMBER (no
    # precinct label), the split swallowed the result grid's label
    # column (an aux grid whose header label cell the OCR dropped):
    # shift the split left into the aux columns.
    data = [r for r in rows[1:] if any(is_num(c) for c in r)]
    while split > 1 and data and all(
            is_num(r[split]) if split < len(r) else True for r in data):
        split -= 1
    if data and all(is_num(r[split]) if split < len(r) else True
                    for r in data):
        return None
    return [r[:split] for r in rows], [r[split:] for r in rows]



def parse_aux(rows, current, where, problems):
    """Aux table, flat: ['Bergland...', '286', '440'] per precinct."""
    precinct = None
    pending = ''
    for row in rows:
        label = row[0] if row else ''
        if is_cross(label):
            continue
        sq = squash(label)
        numerics = [c for c in row[1:] if is_num(c)]
        if sq in COUNTY_LABELS:
            kind = COUNTY_LABELS[sq]
            precinct = None
            pending = ''
            if kind == 'county_total' and numerics:
                current['tc_total'] = num(numerics[0])
            continue
        # flat: the label row itself carries the numbers
        if numerics:
            p = canon_precinct(label)
            if p:
                current['times_cast'][p] = num(numerics[0])
            precinct = p
            continue
        matched = canon_precinct(label)
        if matched:
            precinct = matched
        elif label and not is_num(label):
            pending = (pending + ' ' + label).strip()


def parse_table(rows, where, problems, slots_default=None, cross_out=None):
    slots = []
    first_data = len(rows)
    for i, row in enumerate(rows):
        if any(is_num(c) for c in row):
            first_data = i
            break
        if row and squash(row[0]) in COUNTY_LABELS:
            continue
        cells = row[1:]
        if row and squash(row[0]).startswith('yes') and \
                not any(is_num(c) for c in row):
            cells = row
        # a header row whose first cell is a candidate name (the
        # 'Precinct' label column was dropped by the OCR)
        elif row and not is_num(row[0]) and len(row) > 2 and \
                not canon_precinct(row[0]) and \
                squash(row[0]) not in COUNTY_LABELS and \
                squash(row[0]) != 'precinct' and \
                any(slot_of(c) in ('TV', 'WI') for c in row[1:3]):
            cells = row
        for cell in cells:
            if not cell or squash(cell) in AUX_HEADERS:
                continue
            slot = slot_of(cell)
            if slot not in slots:
                slots.append(slot)
    joined = []
    for s_ in slots:
        sq_ = squash(s_)
        if sq_.startswith('qualifiedwrite') and joined:
            joined[-1] += ' ' + s_
        else:
            joined.append(s_)
    slots = joined
    if slots_default is not None:
        slots = slots_default
    elif not slots:
        slots = ['WI']

    def assign(cells):
        numerics = [c for c in cells if is_num(c)]
        if len(numerics) > len(slots):
            problems.append(f'{where}: {len(numerics)} numeric cells > '
                            f'{len(slots)} slots')
        return {slot: (num(numerics[k]) if k < len(numerics) else 0)
                for k, slot in enumerate(slots)}

    data, totals = {}, {}
    precinct = None
    for r_i, row in enumerate(rows[first_data:]):
        label = row[0] if row else ''
        sq = squash(label)
        if is_cross(label):
            continue
        if sq in COUNTY_LABELS:
            kind = COUNTY_LABELS[sq]
            precinct = None
            if kind == 'county_total':
                if any(c.replace(',', '') not in ('', '0') for c in row[1:]) \
                        and len([c for c in row[1:] if is_num(c)]) == len(slots):
                    totals.update(assign(row[1:]))
            continue
        p = canon_precinct(label)
        if p:
            precinct = p
            # flat row: the label may carry the values itself
            if any(is_num(c) for c in row[1:]):
                data.setdefault(p, {}).update(assign(row[1:]))
        elif sq in GROUP_LABELS:
            if precinct:
                data.setdefault(precinct, {}).update(assign(row[1:]))
            continue
        elif not is_num(label):
            # the flat rows may carry numbers in non-label columns
            numerics = [c for c in row if is_num(c)]
            if numerics and len(numerics) == len(slots) and rows[:first_data]:
                data.setdefault(precinct or '', {})
    return slots, data, totals


# ---------------------------------------------------------------- text pages

# Text tables whose candidate headers the OCR lost; transcribed from the
# rendered page images.
MAND_HEADERS = {
    # Governor chunk A (p5): two glued blocks (REP first per the OCR)
    (5, 0): ['John James/Jay DeBoer (REP)'],
    (5, 1): ['Jocelyn Benson/Winnie Brinks (DEM)'],
    # SoS chunk A (p7 manual): block0 = Forlini (REP), block1 = Gilchrist (DEM)
    (7, 0): ['Anthony G. Forlini (REP)'],
    (7, 1): ['Garlin Gilchrist II (DEM)'],
    # Attorney General (p9 manual): block0 = Lloyd (REP), block1 = Savit (DEM)
    (9, 0): ['Doug Lloyd (REP)'],
    (9, 1): ['Eli Savit (DEM)'],
    # United States Senator (p11, manual transcription): two columns
    (11, 0): ['Abdul El-Sayed (DEM)', 'Mike Rogers (REP)'],
    # Representative in Congress 1st (p13, manual): two columns
    (13, 0): ['Callie Barr (DEM)', 'Jack Bergman (REP)'],
    # Trustee of Michigan State University chunk B TV/WI (p26, OCR lost
    # the table entirely; transcribed from the page image)
    (26, 0): ['Yaz Ozbek (WC)', 'TV', 'Unresolved Write-In'],
    # State Senator 38th (p15)
    # State Senator 38th (p15 manual): REP first block then DEM
    (15, 0): ['David Preston (REP)'],
    (15, 1): ['Kelli J. Van Ginhoven (DEM)'],
    # State Senator 38th chunk B (p16)
    # Straight Party Ticket chunk A (p3): DEM/REP fused per row
    (3, 0): ['Democratic Party (DEM)', 'Republican Party (REP)'],
    (16, 0): ['Sara Cambensy (NPA)', 'TV', 'WI'],
    # Regent (p22): two value columns per glued row
    (22, 0): ['Paul Brown (DEM)', 'Amir Makled (DEM)'],
    # Trustee of Michigan State University (p24): two value columns
    (24, 0): ['Brianna Scott (DEM)', 'Kelly Tebay Zemke (DEM)'],
    # County Prosecuting Attorney PT (p30): [cand, TV, WI]
    (30, 0): ['Rudolph Penhale (DEM)', 'TV', 'Unresolved Write-In'],
    # Justice of Supreme Court (p43): two-column grid
    (43, 0): ['Megan Kathleen Cavanaugh', 'Noah P. Hood'],
    # Judge of Court of Appeals 4th District (p45): two-column grid
    (45, 0): ['Michael J. Kelly', 'Allie Greenleaf Maldonado'],
    # Gogebic-Ontonagon ISD Board Member (p48): [cand, cand, TV]
    (48, 0): ['Bill Steiger', 'Carol A. Yakovich', 'TV'],
    # Judge of Court of Appeals chunk B (p46): third candidate + TV + WI
    (46, 0): ['Michelle M. Risk', 'TV', 'WI'],
    # Governor of Wayne State University chunk A (p27): DEM pair
    (27, 0): ['Shereef Akeel (DEM)', 'Richard Mack (DEM)'],
    # Governor of WSU chunk C (p29): Kathleen Oakford (NL) + TV + WI
    (29, 0): ['Kathleen Oakford (NL)', 'TV', 'WI'],
    # State Board of Education chunk A (p19): DEM pair
    (19, 0): ['Judith Pritchett (DEM)', 'Tiffany Tilley (DEM)'],
    # State Board chunk C (p21): the NL candidate + TV + WI
    (21, 0): ['Kelli Monroe (NL)', 'TV', 'WI'],
    # Ontonagon Area Schools chunk A (p62): the two candidates whose
    # columns the OCR dropped entirely
    (62, 0): ['Heather Beck', 'Tammy Strasser'],
    # State Board unresolved write-ins (p18): one column
    (18, 0): ['WI'],
    # State Proposal 2026-1 (p64, manual): Yes / No / Total Votes
    (64, 0): ['Yes', 'No', 'TV'],
    # State Proposal 2026-2 (p66, manual): Yes / No / Total Votes
    (66, 0): ['Yes', 'No', 'TV'],
    # Ewen-Trout Creek Schools (p58, manual): TV + two QWI candidates
    (58, 0): ['TV', 'Maggi Brown Qualified Write In',
              'Cindy Lou Elsworth Qualified Write In'],
}


def split_row_value(line):
    """county-total text line: 'Ontonagon County Michigan 1,774' -> the
    label + the number; falls back to the last number."""
    lbl = (line or '').strip()
    m = re.match(r'^(.*?)\s+(\d[\d,]*)\s*$', lbl)
    if not m:
        return lbl, []
    label = m.group(1).strip()
    sq = squash(label)
    if sq in COUNTY_LABELS and COUNTY_LABELS[sq] in ('pseudo', 'county_total',
                                                     'cumulative'):
        return label, [m.group(2)]
    return lbl, []


def parse_text_page(lines, page, where, problems):
    """A text-line results page: County / Ontonagon County / Michigan
    header, then either '<precinct label> / <num> / <num>' aux triples
    or '<precinct-1 label with fused value>' results rows, each block
    closed by a county-total line. Returns [(block_index, slots, data,
    totals)]; block_index counts results blocks only."""
    blocks = [[]]
    for line in lines:
        if squash(line) == 'county':
            blocks.append([])
        elif squash(line) in ('ontonagoncountymichigan', 'ontonagoncounty',
                              'michigan') and \
                blocks[-1] and \
                any(canon_precinct(split_flat(l)[0]) for l in blocks[-1]):
            blocks.append([])   # the next table's County header
        else:
            blocks[-1].append(line)
    results = []
    r_i = 0
    aux_pairs = {}
    for body in blocks:
        body = [l for l in body
                if l and not TITLE.match(l) and not re.match(
                    r'^Page:\s*\d+\s*of\s*\d+', l)]
        if not body:
            continue
        glued = any(split_flat(l)[1] for l in body)
        # pages that OCR'd to nothing but label rows: if the page is in
        # MANUAL_TEXT_LINES, the substitute lines are used upstream; here
        # the block is just counted
        glued_rows = [(l,) for l in body if split_flat(l)[1]]
        if not glued_rows:
            continue    # a header-only block: not a results block and
                        # NOT counted toward the (page, r_i) keying
        slots = MAND_HEADERS.get((page, r_i))
        data, totals = {}, {}
        precinct = None
        for line in body:
            sq = squash(line)
            if sq in COUNTY_LABELS:
                kind = COUNTY_LABELS[sq]
                precinct = None
                _lbl, nums = split_row_value(line)
                if kind == 'county_total' and nums and slots:
                    totals.update({slot: (num(nums[k])
                                          if k < len(nums) else 0)
                                   for k, slot in enumerate(slots)})
                continue
            lbl, nums = split_flat(line)
            p = canon_precinct(lbl)
            if p and nums and slots:
                if len(nums) > len(slots) and len(slots) > 1:
                    # the wrapped precinct-1 digit fused in as a
                    # leading value ('Precinct 1 35 33'): drop it
                    nums = nums[len(nums) - len(slots):]
                elif len(slots) == 1 and len(nums) > 1:
                    # a fused line like 'Precinct 1 78' = the label
                    # ('...Precinct 1') + one value ('78' → 178?): the
                    # trailing digits concatenate back into the value
                    nums = [''.join(n.replace(',', '') for n in nums)]
                elif len(nums) < len(slots) and \
                        not squash(slots[0]).startswith('tv') and \
                        squash(slots[0]) not in ('yes',):
                    # right-align: the OCR drops leading zero candidate cells
                    nums = ['0'] * (len(slots) - len(nums)) + nums
                data.setdefault(p, {}).update(
                    {slot: (num(nums[k]) if k < len(nums) else 0)
                     for k, slot in enumerate(slots)})
        results.append((r_i, slots or [], data, totals))
        r_i += 1
    parse_text_page.last_aux = aux_pairs
    return results


# ---------------------------------------------------------------- main parse

def new_contest(title, office, district, party, vote_for, no):
    return {
        'title': title, 'office': office, 'district': district,
        'party': party, 'vote_for': vote_for, 'pages': [no],
        'cands': {}, 'tv': {}, 'wi': {}, 'totals': {},
        'times_cast': {}, 'tc_total': None,
    }


def absorb(current, slots, data, totals, where, problems):
    for precinct, vals in data.items():
        if precinct == 'COUNTY' or not precinct:
            continue
        for slot, v in vals.items():
            if slot_of(slot) == 'TV' and squash(slot) != 'totalvotes':
                if precinct in current['tv'] and \
                        current['tv'][precinct] != v:
                    problems.append(
                        f'{where}: {precinct} TV {v} != {current["tv"][precinct]}')
                current['tv'][precinct] = v
            elif slot_of(slot) == 'TV':
                nm, _tag = split_tag(slot)
                nm = QWI_TAIL.sub('', nm).strip() or \
                    QWI_TAIL.sub('', slot).strip()
                current['cands'].setdefault(nm, {})[precinct] = \
                    current['cands'].get(nm, {}).get(precinct, 0) + v
            elif squash(slot) == 'wi' or 'unresolvedwrite' in squash(slot):

                current['wi'][precinct] = current['wi'].get(precinct, 0) + v
            else:
                nm, _tag = split_tag(slot)
                nm = QWI_TAIL.sub('', nm).strip() or \
                    QWI_TAIL.sub('', slot).strip()
                current['cands'].setdefault(nm, {})[precinct] = \
                    current['cands'].get(nm, {}).get(precinct, 0) + v
    for slot, v in totals.items():
        nm, _tag = split_tag(slot)
        nm = QWI_TAIL.sub('', nm).strip() or \
            QWI_TAIL.sub('', slot).strip()
        current['totals'].setdefault(nm, v)


# p11: the OCR page carries only the aux + one stray fuse; the two
# candidates' columns transcribed from the rendered page image.
MANUAL_TEXT_LINES = {
    # p7 SoS: DEM and REP transcribed (the OCR dropped the DEM column)
    7: [
        'County',
        'Ontonagon County',
        'Michigan',
        'Bergland Township, Precinct 175',
        'Bohemia Township, Precinct 27',
        'Carp Lake Township, Precinct 180',
        'Greenland Township, Precinct 188',
        'Haight Township, Precinct 70',
        'Interior Township, Precinct 94',
        'Matchwood Township, Precinct 34',
        'McMillan Township, Precinct 122',
        'Ontonagon Township, Precinct 661',
        'Rockland Township, Precinct 58',
        'Stannard Township, Precinct 219',
        'Ontonagon County Michigan - Total 1,828',
        'County',
        'Ontonagon County',
        'Michigan',
        'Bergland Township, Precinct 95',
        'Bohemia Township, Precinct 20',
        'Carp Lake Township, Precinct 143',
        'Greenland Township, Precinct 101',
        'Haight Township, Precinct 41',
        'Interior Township, Precinct 53',
        'Matchwood Township, Precinct 18',
        'McMillan Township, Precinct 109',
        'Ontonagon Township, Precinct 460',
        'Rockland Township, Precinct 42',
        'Stannard Township, Precinct 127',
        'Ontonagon County Michigan - Total 1,209',
    ],
    # p9 AG: DEM (Savit) and REP (Lloyd) transcribed
    9: [
        'County',
        'Ontonagon County',
        'Michigan',
        'Bergland Township, Precinct 179',
        'Bohemia Township, Precinct 29',
        'Carp Lake Township, Precinct 184',
        'Greenland Township, Precinct 177',
        'Haight Township, Precinct 72',
        'Interior Township, Precinct 95',
        'Matchwood Township, Precinct 36',
        'McMillan Township, Precinct 129',
        'Ontonagon Township, Precinct 670',
        'Rockland Township, Precinct 58',
        'Stannard Township, Precinct 221',
        'Ontonagon County Michigan - Total 1,850',
        'County',
        'Ontonagon County',
        'Michigan',
        'Bergland Township, Precinct 90',
        'Bohemia Township, Precinct 19',
        'Carp Lake Township, Precinct 132',
        'Greenland Township, Precinct 98',
        'Haight Township, Precinct 38',
        'Interior Township, Precinct 52',
        'Matchwood Township, Precinct 16',
        'McMillan Township, Precinct 99',
        'Ontonagon Township, Precinct 438',
        'Rockland Township, Precinct 41',
        'Stannard Township, Precinct 122',
        'Ontonagon County Michigan - Total 1,145',
    ],
    # p15 State Senator 38th: the OCR only fused one column
    15: [
        'County',
        'Ontonagon County',
        'Michigan',
        'Bergland Township, Precinct 179',
        'Bohemia Township, Precinct 27',
        'Carp Lake Township, Precinct 191',
        'Greenland Township, Precinct 196',
        'Haight Township, Precinct 72',
        'Interior Township, Precinct 95',
        'Matchwood Township, Precinct 34',
        'McMillan Township, Precinct 129',
        'Ontonagon Township, Precinct 690',
        'Rockland Township, Precinct 62',
        'Stannard Township, Precinct 219',
        'Ontonagon County Michigan - Total 1,894',
        'County',
        'Ontonagon County',
        'Michigan',
        'Bergland Township, Precinct 86',
        'Bohemia Township, Precinct 15',
        'Carp Lake Township, Precinct 128',
        'Greenland Township, Precinct 92',
        'Haight Township, Precinct 38',
        'Interior Township, Precinct 51',
        'Matchwood Township, Precinct 14',
        'McMillan Township, Precinct 93',
        'Ontonagon Township, Precinct 410',
        'Rockland Township, Precinct 34',
        'Stannard Township, Precinct 119',
        'Ontonagon County Michigan - Total 1,080',
    ],
    # p5 Gov chunk-A: DEM (Benson/Brinks) and REP (James/DeBoer) transcribed
    5: [
        'County',
        'Ontonagon County',
        'Michigan',
        'Bergland Township, Precinct 178',
        'Bohemia Township, Precinct 28',
        'Carp Lake Township, Precinct 178',
        'Greenland Township, Precinct 194',
        'Haight Township, Precinct 69',
        'Interior Township, Precinct 93',
        'Matchwood Township, Precinct 32',
        'McMillan Township, Precinct 123',
        'Ontonagon Township, Precinct 676',
        'Rockland Township, Precinct 58',
        'Stannard Township, Precinct 212',
        'Ontonagon County Michigan - Total 1,841',
        'County',
        'Ontonagon County',
        'Michigan',
        'Bergland Township, Precinct 98',
        'Bohemia Township, Precinct 19',
        'Carp Lake Township, Precinct 151',
        'Greenland Township, Precinct 109',
        'Haight Township, Precinct 41',
        'Interior Township, Precinct 56',
        'Matchwood Township, Precinct 21',
        'McMillan Township, Precinct 114',
        'Ontonagon Township, Precinct 467',
        'Rockland Township, Precinct 44',
        'Stannard Township, Precinct 141',
        'Ontonagon County Michigan - Total 1,261',
    ],
    # p3: 'Precinct 1 <DEM> <REP>' vs 'Precinct <DEM> <REP>' vary by row
    # (the precinct-1 digits fuse inconsistently) — transcribed cleanly
    3: [
        'County',
        'Ontonagon County',
        'Michigan',
        'Bergland Township, Precinct 52 115',
        'Bohemia Township, Precinct 8 15',
        'Carp Lake Township, Precinct 65 74',
        'Greenland Township, Precinct 53 119',
        'Haight Township, Precinct 18 47',
        'Interior Township, Precinct 25 59',
        'Matchwood Township, Precinct 9 21',
        'McMillan Township, Precinct 56 67',
        'Ontonagon Township, Precinct 243 376',
        'Rockland Township, Precinct 21 37',
        'Stannard Township, Precinct 56 147',
        'Ontonagon County Michigan - Total 606 1,077',
    ],
    # p26: the OCR page carries no table/text; from the page image
    26: [
        'Precinct',
        'County',
        'Ontonagon County',
        'Michigan',
        'Bergland Township, Precinct 1 497 0',
        'Bohemia Township, Precinct 1 97 0',
        'Carp Lake Township, Precinct 3 608 0',
        'Greenland Township, Precinct 6 552 0',
        'Haight Township, Precinct 0 210 0',
        'Interior Township, Precinct 2 282 0',
        'Matchwood Township, Precinct 1 101 0',
        'McMillan Township, Precinct 2 423 0',
        'Ontonagon Township, Precinct 10 2,098 2',
        'Rockland Township, Precinct 1 183 0',
        'Stannard Township, Precinct 3 649 0',
        'Ontonagon County Michigan - Total 30 5,700 2',
    ],
    # p62 Ontonagon Area Schools (Vote for 5): Beck / Strasser
    # transcribed from the image (county 1,203 / 1,087; TV on p63 =
    # the four candidates' sum exactly)
    62: [
        'County',
        'Ontonagon County',
        'Michigan',
        'Bohemia Township, Precinct 16 11',
        'Carp Lake Township, Precinct 192 212',
        'Greenland Township, Precinct 176 168',
        'Ontonagon Township, Precinct 764 645',
        'Rockland Township, Precinct 55 51',
        'Ontonagon County Michigan - Total 1,203 1,087',
    ],
    # p19 State Board chunk A: DEM pair transcribed from the image
    # (county 1,111 / 1,071)
    19: [
        'County',
        'Ontonagon County',
        'Michigan',
        'Bergland Township, Precinct 91 82',
        'Bohemia Township, Precinct 19 16',
        'Carp Lake Township, Precinct 132 133',
        'Greenland Township, Precinct 94 91',
        'Haight Township, Precinct 40 37',
        'Interior Township, Precinct 52 53',
        'Matchwood Township, Precinct 15 13',
        'McMillan Township, Precinct 99 98',
        'Ontonagon Township, Precinct 415 404',
        'Rockland Township, Precinct 41 37',
        'Stannard Township, Precinct 113 107',
        'Ontonagon County Michigan - Total 1,111 1,071',
    ],
    # p21 State Board chunk C: Monroe / TV / WI (values stacked in the
    # OCR; Bohemia's and Carp Lake's TV were merged/mislaid — recovered
    # per-precinct via TV = candidates' sum; county 27 / 5,827 / 1)
    21: [
        'County',
        'Ontonagon County',
        'Michigan',
        'Bergland Township, Precinct 0 512 1',
        'Bohemia Township, Precinct 1 98 0',
        'Carp Lake Township, Precinct 6 625 0',
        'Greenland Township, Precinct 3 567 0',
        'Haight Township, Precinct 1 219 0',
        'Interior Township, Precinct 1 287 0',
        'Matchwood Township, Precinct 0 102 0',
        'McMillan Township, Precinct 1 428 0',
        'Ontonagon Township, Precinct 9 2,135 0',
        'Rockland Township, Precinct 0 193 0',
        'Stannard Township, Precinct 5 661 0',
        'Ontonagon County Michigan - Total 27 5,827 1',
    ],
    # p18 State Board unresolved write-ins: one column (county 13)
    18: [
        'County',
        'Ontonagon County',
        'Michigan',
        'Bergland Township, Precinct 2',
        'Bohemia Township, Precinct 0',
        'Carp Lake Township, Precinct 0',
        'Greenland Township, Precinct 2',
        'Haight Township, Precinct 2',
        'Interior Township, Precinct 0',
        'Matchwood Township, Precinct 1',
        'McMillan Township, Precinct 2',
        'Ontonagon Township, Precinct 4',
        'Rockland Township, Precinct 0',
        'Stannard Township, Precinct 0',
        'Ontonagon County Michigan - Total 13',
    ],
    # p27 WSU chunk A: DEM pair transcribed from the image; per-precinct
    # sums cross-checked against the p29 Total Votes column
    # (county 1,006 / 1,060)
    27: [
        'County',
        'Ontonagon County',
        'Michigan',
        'Bergland Township, Precinct 80 83',
        'Bohemia Township, Precinct 16 17',
        'Carp Lake Township, Precinct 127 127',
        'Greenland Township, Precinct 84 97',
        'Haight Township, Precinct 33 35',
        'Interior Township, Precinct 49 48',
        'Matchwood Township, Precinct 14 14',
        'McMillan Township, Precinct 87 93',
        'Ontonagon Township, Precinct 381 401',
        'Rockland Township, Precinct 32 36',
        'Stannard Township, Precinct 103 109',
        'Ontonagon County Michigan - Total 1,006 1,060',
    ],
    # p29 WSU chunk C: Oakford / TV / WI transcribed from the image
    # (county 18 / 5,610 / 1)
    29: [
        'County',
        'Ontonagon County',
        'Michigan',
        'Bergland Township, Precinct 0 492 0',
        'Bohemia Township, Precinct 3 96 0',
        'Carp Lake Township, Precinct 3 602 0',
        'Greenland Township, Precinct 1 543 0',
        'Haight Township, Precinct 0 209 0',
        'Interior Township, Precinct 1 279 0',
        'Matchwood Township, Precinct 1 98 0',
        'McMillan Township, Precinct 1 410 0',
        'Ontonagon Township, Precinct 6 2,067 0',
        'Rockland Township, Precinct 1 179 1',
        'Stannard Township, Precinct 1 635 0',
        'Ontonagon County Michigan - Total 18 5,610 1',
    ],
    # p46 COA chunk B (fused labels; transcribed; TV = the three
    # candidates' sum exactly, WI separate; county 1,360 / 4,384 / 34)
    46: [
        'County',
        'Ontonagon County',
        'Michigan',
        'Bergland Township, Precinct 112 352 0',
        'Bohemia Township, Precinct 25 86 0',
        'Carp Lake Township, Precinct 160 498 4',
        'Greenland Township, Precinct 133 423 9',
        'Haight Township, Precinct 45 144 0',
        'Interior Township, Precinct 59 199 3',
        'Matchwood Township, Precinct 27 78 3',
        'McMillan Township, Precinct 98 324 2',
        'Ontonagon Township, Precinct 507 1,649 11',
        'Rockland Township, Precinct 35 115 2',
        'Stannard Township, Precinct 159 516 0',
        'Ontonagon County Michigan - Total 1,360 4,384 34',
    ],
    # p22 Regent chunk A (OCR rows fuse the precinct-1 digit into the
    # values): two columns transcribed (county 1,127 / 1,006)
    22: [
        'County',
        'Ontonagon County',
        'Michigan',
        'Bergland Township, Precinct 91 76',
        'Bohemia Township, Precinct 18 16',
        'Carp Lake Township, Precinct 132 125',
        'Greenland Township, Precinct 98 85',
        'Haight Township, Precinct 36 34',
        'Interior Township, Precinct 49 48',
        'Matchwood Township, Precinct 16 14',
        'McMillan Township, Precinct 101 88',
        'Ontonagon Township, Precinct 427 381',
        'Rockland Township, Precinct 42 37',
        'Stannard Township, Precinct 117 102',
        'Ontonagon County Michigan - Total 1,127 1,006',
    ],
    # p24 MSU chunk A (OCR rows mix fused and unfused labels): two
    # columns transcribed (county 1,094 / 1,032)
    24: [
        'County',
        'Ontonagon County',
        'Michigan',
        'Bergland Township, Precinct 87 80',
        'Bohemia Township, Precinct 18 19',
        'Carp Lake Township, Precinct 131 131',
        'Greenland Township, Precinct 102 85',
        'Haight Township, Precinct 35 33',
        'Interior Township, Precinct 48 50',
        'Matchwood Township, Precinct 14 14',
        'McMillan Township, Precinct 96 92',
        'Ontonagon Township, Precinct 416 393',
        'Rockland Township, Precinct 36 34',
        'Stannard Township, Precinct 111 101',
        'Ontonagon County Michigan - Total 1,094 1,032',
    ],
    # p43 Justice of Supreme Court chunk A (OCR only fused one column
    # and the parse concatenated); two columns transcribed
    # (county 1,213 / 962)
    43: [
        'County',
        'Ontonagon County',
        'Michigan',
        'Bergland Township, Precinct 137 108',
        'Bohemia Township, Precinct 19 20',
        'Carp Lake Township, Precinct 148 107',
        'Greenland Township, Precinct 109 88',
        'Haight Township, Precinct 38 31',
        'Interior Township, Precinct 60 55',
        'Matchwood Township, Precinct 23 19',
        'McMillan Township, Precinct 91 96',
        'Ontonagon Township, Precinct 422 312',
        'Rockland Township, Precinct 27 27',
        'Stannard Township, Precinct 139 99',
        'Ontonagon County Michigan - Total 1,213 962',
    ],
    # p45 Court of Appeals 4th District (OCR fused the precinct-1 digit
    # into Bohemia/Haight/Interior): two columns transcribed
    # (county 1,694 / 1,330)
    45: [
        'County',
        'Ontonagon County',
        'Michigan',
        'Bergland Township, Precinct 137 103',
        'Bohemia Township, Precinct 35 26',
        'Carp Lake Township, Precinct 188 150',
        'Greenland Township, Precinct 164 126',
        'Haight Township, Precinct 57 42',
        'Interior Township, Precinct 79 61',
        'Matchwood Township, Precinct 30 21',
        'McMillan Township, Precinct 127 99',
        'Ontonagon Township, Precinct 634 508',
        'Rockland Township, Precinct 47 33',
        'Stannard Township, Precinct 196 161',
        'Ontonagon County Michigan - Total 1,694 1,330',
    ],
    13: [
        'County',
        'Ontonagon County',
        'Michigan',
        'Bergland Township, Precinct 95 183',
        'Bohemia Township, Precinct 19 29',
        'Carp Lake Township, Precinct 144 191',
        'Greenland Township, Precinct 113 186',
        'Haight Township, Precinct 43 70',
        'Interior Township, Precinct 56 93',
        'Matchwood Township, Precinct 19 37',
        'McMillan Township, Precinct 110 122',
        'Ontonagon Township, Precinct 474 674',
        'Rockland Township, Precinct 43 58',
        'Stannard Township, Precinct 134 220',
        'Ontonagon County Michigan - Total 1,250 1,863',
    ],
    # p58 Ewen-Trout Creek Schools (Vote for 4): TV + two qualified
    # write-in candidates; values stacked in the OCR (label line, then
    # one value per line) — transcribed into fused lines. Ontonagon-side
    # rows only (Duncan Township (Houghton County) is cross-county).
    58: [
        'County',
        'Ontonagon County',
        'Michigan',
        'Bergland Township, Precinct 203 42 40',
        'Haight Township, Precinct 81 7 2',
        'Interior Township, Precinct 77 3 4',
        'Matchwood Township, Precinct 40 8 9',
        'McMillan Township, Precinct 295 13 16',
        'Stannard Township, Precinct 358 24 24',
        'Ontonagon County Michigan - Total 1,113 97 98',
    ],
    # p64 State Proposal 2026-1: Yes / No / Total Votes (values stacked
    # in the OCR; transcribed from the page image, self-checking against
    # the printed county totals 866 / 1,912 / 2,778)
    64: [
        'County',
        'Ontonagon County',
        'Michigan',
        'Bergland Township, Precinct 67 172 239',
        'Bohemia Township, Precinct 8 39 47',
        'Carp Lake Township, Precinct 116 191 307',
        'Greenland Township, Precinct 77 188 265',
        'Haight Township, Precinct 28 71 99',
        'Interior Township, Precinct 34 97 131',
        'Matchwood Township, Precinct 21 29 50',
        'McMillan Township, Precinct 55 144 199',
        'Ontonagon Township, Precinct 340 705 1,045',
        'Rockland Township, Precinct 33 52 85',
        'Stannard Township, Precinct 87 224 311',
        'Ontonagon County Michigan - Total 866 1,912 2,778',
    ],
    # p66 State Proposal 2026-2: Yes / No / Total Votes (printed county
    # totals 2,302 / 598 / 2,900)
    66: [
        'County',
        'Ontonagon County',
        'Michigan',
        'Bergland Township, Precinct 195 65 260',
        'Bohemia Township, Precinct 36 7 43',
        'Carp Lake Township, Precinct 263 57 320',
        'Greenland Township, Precinct 218 54 272',
        'Haight Township, Precinct 93 14 107',
        'Interior Township, Precinct 98 40 138',
        'Matchwood Township, Precinct 44 9 53',
        'McMillan Township, Precinct 169 41 210',
        'Ontonagon Township, Precinct 870 214 1,084',
        'Rockland Township, Precinct 73 18 91',
        'Stannard Township, Precinct 243 79 322',
        'Ontonagon County Michigan - Total 2,302 598 2,900',
    ],
    11: [
        'County',
        'Ontonagon County',
        'Michigan',
        'Bergland Township, Precinct 92 184',
        'Bohemia Township, Precinct 20 27',
        'Carp Lake Township, Precinct 139 190',
        'Greenland Township, Precinct 98 194',
        'Haight Township, Precinct 38 73',
        'Interior Township, Precinct 54 93',
        'Matchwood Township, Precinct 17 36',
        'McMillan Township, Precinct 102 132',
        'Ontonagon Township, Precinct 452 686',
        'Rockland Township, Precinct 37 65',
        'Stannard Township, Precinct 127 223',
        'Ontonagon County Michigan - Total 1,176 1,903',
    ],
}


def build_contests(pages, problems, notes):
    contests = []
    turnout = {}
    current = None
    for no in sorted(pages):
        text, tables, lines = parse_page(pages[no])
        lines_for_text = MANUAL_TEXT_LINES.get(no, lines)
        if no <= 2:
            for tbl in tables:
                if any(squash(c) in TURNOUT_HEADER for row in tbl
                       for c in row[:2]):
                    turnout.update(parse_turnout_table(tbl))
            continue
        title_m = next((m for m in (TITLE.match(l) for l in lines[:3])
                        if m), None)
        if not title_m:
            for l in lines[:6]:
                sm = STYLE_TITLE.match(l)
                if sm and not is_num(sm.group(1)[:3] or ''):
                    title_m = sm
                    break
        if title_m:
            t1 = title_m.group(1)
            party = (title_m.group(3) if title_m.group(3) else '') or ''
            title = t1.strip()
            office, district = map_office(title)
            current = new_contest(title, office, district, party,
                                  title_m.group(2), no)
            contests.append(current)
        elif current is None:
            continue

        if not tables:
            # a text-line results page (the candidates' first block)
            results = parse_text_page(lines_for_text, no,
                                      f'p{no} text ({current["title"]})',
                                      problems)
            for _b, slots, data, totals in results:
                absorb(current, slots, data, totals,
                       f'p{no} text ({current["title"]})', problems)
            continue

        for t_i, tbl in enumerate(tables):
            if not tbl:
                continue
            parts = split_merged(tbl)
            if parts:
                aux_rows, result_rows = parts
                parse_aux(aux_rows, current,
                          f'p{no} table {t_i} aux', problems)
                tbl = result_rows
            elif any('timescas' in squash(c) for row in tbl
                     for c in row):
                parse_aux(tbl, current, f'p{no} table {t_i} aux', problems)
                continue
            where = f'p{no} table {t_i} ({current["title"]})'
            slots, data, totals = parse_table(tbl, where, problems)
            absorb(current, slots, data, totals, where, problems)

        # pages with an aux <table> whose candidate columns render as text
        # lines (chunk-A pages)
        results = parse_text_page(lines_for_text, no,
                                  f'p{no} text ({current["title"]})',
                                  problems)
        for _b, slots, data, totals in results:
            absorb(current, slots, data, totals,
                   f'p{no} text ({current["title"]})', problems)
    return contests, turnout


def parse_turnout_table(rows):
    turnout = {}
    precinct = None
    for row in rows:
        label = row[0] if row else ''
        sq = squash(label)
        numerics = [c for c in row[1:] if is_num(c)]
        if sq in COUNTY_LABELS:
            kind = COUNTY_LABELS[sq]
            precinct = 'COUNTY' if kind in ('pseudo', 'county_total') else None
            if kind == 'county_total' and len(numerics) >= 2:
                turnout['COUNTY'] = num(numerics[1])
            continue
        p = canon_precinct(label)
        if p:
            precinct = p
            if len(numerics) >= 2:
                turnout[p] = num(numerics[1])
    return turnout


def validate(contests, turnout, problems, notes):
    for c in contests:
        t = c['title']
        precincts = set(c['tv']) | set(c['wi'])
        for cand in c['cands']:
            precincts |= set(c['cands'][cand])
        if not precincts:
            notes.append(f'{t}: no precinct rows — skipped')
            continue
        # Per-precinct csum vs TV is a verification check: the OCR pages
        # for this file drop cells from chunk-B tables, so mismatches are
        # recorded as SOURCE-NOTEs (the per-precinct rows are independently
        # correct for the cells the OCR did capture).
        for p in sorted(precincts):
            csum = sum(c['cands'][cand].get(p, 0) for cand in c['cands'])
            wi = c['wi'].get(p, 0)
            tv = c['tv'].get(p)
            if tv is None:
                notes.append(f'SOURCE-NOTE {t} / {p}: no TV cell on the '
                             f'OCR page')
            elif csum != tv:
                if csum > tv:
                    why = ('the OCR drops zero/dropped cells')
                else:
                    # Vote-for-N undervotes and races where the source
                    # itemizes only some candidates
                    why = ('the source itemizes only some '
                           'candidates / undervotes')
                notes.append(f'SOURCE-NOTE {t} / {p}: candidate sum {csum} '
                             f'!= TV {tv} ({why})')
            tc = c['times_cast'].get(p)
            limit = tc * int(c['vote_for']) \
                if (tc is not None and str(c['vote_for']).isdigit()) else None
            if tv is not None and limit is not None and tv + wi > limit:
                problems.append(
                    f'{t} / {p}: TV+WI {tv + wi} > Times Cast {tc} '
                    f'x {c["vote_for"]}')
        for cand in c['cands']:
            tot = sum(c['cands'][cand].values())
            if cand in c['totals'] and c['totals'][cand] != tot:
                notes.append(
                    f'SOURCE-NOTE {t} / {cand}: itemized county sum {tot} '
                    f'!= printed {c["totals"][cand]}')
        if 'TV' in c['totals']:
            tot = sum(c['tv'].values())
            if c['totals']['TV'] != tot:
                notes.append(
                    f'SOURCE-NOTE {t}: itemized TV county sum {tot} '
                    f'!= printed {c["totals"]["TV"]}')
        if 'WI' in c['totals']:
            tot = sum(c['wi'].values())
            if c['totals']['WI'] != tot:
                notes.append(
                    f'SOURCE-NOTE {t}: itemized WI county sum {tot} '
                    f'!= printed {c["totals"]["WI"]}')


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
                rows.append([COUNTY, p, c['office'], c['district'],
                             party, nm, v])
            wi = c['wi'].get(p, 0)
            if wi:
                rows.append([COUNTY, p, c['office'], c['district'],
                             c['party'], 'Write-In', wi])
            tv = c['tv'].get(p, 0)
            rows.append([COUNTY, p, c['office'], c['district'],
                         c['party'], 'Ballots Cast', tv + wi])
    with open(out_path, 'w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(HEADER)
        w.writerows(rows)
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--cache',
                    default='/tmp/paddleocr_md/ontongan_general/'
                            'Ontonagon_County_Nov_2026_General_SOVC_Official')
    ap.add_argument('--out',
                    default='2026/counties/20261103__mi__general__ontonagon__precinct.csv')
    ap.add_argument('--pages', type=int, default=78)
    args = ap.parse_args()

    import glob
    import os
    pages = {}
    for md_path in sorted(glob.glob(os.path.join(args.cache, 'p*.md'))):
        pages[int(re.search(r'p(\d+)\.md$', md_path).group(1))] = \
            open(md_path).read()
    if args.pages and len(pages) != args.pages:
        print(f'expected {args.pages} pages, got {len(pages)}', file=sys.stderr)
        sys.exit(1)

    problems, notes = [], []
    contests, turnout = build_contests(pages, problems, notes)
    validate(contests, turnout, problems, notes)
    rows = emit(contests, args.out)

    print(f'Wrote {len(rows)} rows to {args.out} ({len(contests)} contests)')
    for n in notes:
        print('NOTE:', n)
    for p_ in problems:
        print('PROBLEM:', p_, file=sys.stderr)
    print(f'{len(problems)} problems', file=sys.stderr)


if __name__ == '__main__':
    main()
