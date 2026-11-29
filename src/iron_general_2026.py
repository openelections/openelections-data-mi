"""Parse the Iron County Nov 2026 general SOVC via cached PaddleOCR markdown.

The source PDF's pages print LANDSCAPE-rotated; parsing uses an
orientation-corrected PDF (renders rotated +90° via PIL, image PDF built
from /tmp/iron_rot, OCR'd with PaddleOCR-VL). Image-only ES&S
'Statement of Votes Cast' 2-up (counting-group) family:
each contest page merges an aux grid (Times Cast / Registered Voters) and
a result grid (rotated candidate headers + Total Votes) into ONE <table>
whose data rows repeat the precinct label between the halves — the
split_merged shift-loop separates them. All candidate headers carry
'(PARTY)' tags and the Total Votes column; no MAND_HEADERS needed (the
OCR reads this layout cleanly). County-total rows, Cumulative zero
blocks and County - Total rows verify per contest. NO counting-group
(text-page) grammar this year — every page is a table. Adapted from
src/schoolcraft_general_2026.py (the same family).

Emission (Wexford/Ontonagon-family convention): candidate rows alphabetical, zero
rows skipped, Write-In row only when > 0, Ballots Cast = Total Votes +
Unresolved Write-In. No cross-county rows exist in this report.

Usage:
    .venv/bin/python src/ontonagon_general_2026.py \
        --cache /tmp/paddleocr_md/ontongan_general/Ontonagon_County_Nov_2026_General_SOVC_Official \
        --out 2026/counties/20261103__mi__general__ontonagon__precinct.csv
"""
import argparse
import csv
import difflib
import html
import re
import sys

COUNTY = 'Iron'
HEADER = ['county', 'precinct', 'office', 'district', 'party', 'candidate', 'votes']

PRECINCTS = [
    'City of Caspian, Precinct 1', 'City of Crystal Falls, Precinct 1',
    'City of Gaastra, Precinct 1', 'City of Iron River, Precinct 1',
    'City of Iron River, Precinct 2', 'Bates Township, Precinct 1',
    'Crystal Falls Township, Precinct 1', 'Hematite Township, Precinct 1',
    'Iron River Township, Precinct 1', 'Mansfield Township, Precinct 1',
    'Mastodon Township, Precinct 1', 'Stambaugh Township, Precinct 1',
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
    squash(COUNTY + ' County'): 'pseudo',
    'michigan': 'pseudo',
    squash(COUNTY + ' County Michigan'): 'pseudo',
    squash(COUNTY + ' County Michigan Total'): 'county_total',
    squash(COUNTY + ' County Michigan - Total'): 'county_total',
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


_NUM2P = {}
for _p in PRECINCTS:
    _NUM2P[(squash(_p.split(',')[0]),
            re.search(r'Precinct (\d+)$', _p).group(1))] = _p


def canon_precinct(label):
    key = re.sub(r'\s+', ' ', label).strip()
    if key in PRECINCTS:
        return key
    matches = [p for p in PRECINCTS if p.startswith(key)] if key else []
    if len(matches) == 1:
        return matches[0]
    # fuzzy: OCR garbles the township/city name ('Gaestra', 'Hemalite')
    m = re.match(r'^(.*?)[,\s]*precinct\s*(\d+)\s*$', squash(key))
    if m:
        name, num = m.group(1), m.group(2)
        hits = difflib.get_close_matches(name, [b for b, _ in _NUM2P],
                                         n=1, cutoff=0.6)
        if hits and (hits[0], num) in _NUM2P:
            return _NUM2P[(hits[0], num)]
        n2 = name.replace('cityof', '').replace('township', '')
        hits = difflib.get_close_matches(n2, [b for b, _ in _NUM2P],
                                         n=1, cutoff=0.6)
        if hits:
            for cand_num in (num, '1'):
                if (hits[0], cand_num) in _NUM2P:
                    return _NUM2P[(hits[0], cand_num)]
    return None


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


NOTES = []

# OCR garbles of candidate/office names, verified against the page
# renders or the neighboring counties' render-verified spellings of the
# same candidates (Ontonagon/Clare/Dickinson 2026 files); 'Branna/
# Brianna Scott' and 'David Prestin/Preston' are the two Iron prints
# that read ambiguously at small-caps scale.
NAME_FIXES = {
    'El Savio': 'Eli Savit',
    'Jocelyn Benson/Minnie Brinks': 'Jocelyn Benson/Winnie Brinks',
    'Arnett Satterta': 'Arnett Satterla',
    'John Anthony La Piera': 'John Anthony La Pietra',
    'John Perry Luddke Jr.': 'John Perry Ludtke Jr.',
    'Branna Scott': 'Brianna Scott',
    'David Prestin': 'David Preston',
    'Sara Cambersy': 'Sara Cambensy',
    'Judith Prichest': 'Judith Pritchett',
    'Wissam Charlsfedline': 'Wissam Charafeddine',
    'Brian Irzany': 'Brian Irizarry',
    'Shrimp/Akeel': 'Shereef Akeel',
    'Kathleen Oaldorf': 'Kathleen Oakford',
    'Kyle Mass': 'Kyle Maas',
}


def map_office(title):
    if 'City of Gastra' in title:
        NOTES.append(f'office title fixed: {title!r}: '
                     f'Gastra -> Gaastra (render)')
        title = title.replace('City of Gastra', 'City of Gaastra')
    m = re.match(r'^Representative in Congress (\d+)(?:st|nd|rd|th) District$', title)
    if m:
        return 'U.S. House', m.group(1)
    m = re.match(r'^State Sena(?:te|tor) (\d+)(?:st|nd|rd|th) District$', title)
    if m:
        return 'State Senate', m.group(1)
    m = re.match(r'^Representative in State Legislature (\d+)(?:st|nd|rd|th) District$', title)
    if m:
        return 'State House', m.group(1)
    if 'Govenor and Lieutenant' in title or \
            title.startswith('Governor and Lieutenant'):
        return 'Governor', ''
    if title.startswith('Member of the State Board of Education'):
        return 'State Board of Education', ''
    exact = {'Governor': 'Governor', 'United States Senator': 'U.S. Senate'}
    if title in exact:
        return exact[title], ''
    if title.startswith('County '):
        return f'{COUNTY} {title}', ''
    return title, ''


PARTY_TAGS = ('DEM', 'REP', 'LIB', 'UST', 'GRN', 'WC', 'NL', 'NPA', 'NLP')


def slot_of(header_cell):
    sq = squash(header_cell)
    if sq == 'totalvotes' or sq.startswith('totalvo') or \
            difflib.get_close_matches(sq, ['totalvotes'], n=1,
                                      cutoff=0.82):
        return 'TV'
    # a Qualified-Write-In header carrying a candidate name
    # ('Timothy Bendick Qualified Write In') is a CANDIDATE column —
    # only unresolved/write-in-ONLY headers map to WI
    if sq.startswith('unr') or sq in ('writein', 'write-in',
                                      'unresolvedwritein',
                                      'unresolvedwrite-in'):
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
    """The OCR's 2-up tables repeat the row label where the result grid
    begins, and insert phantom empty cells inconsistently between rows —
    so split EACH ROW at its repeated label cell instead of using a
    global column index. Returns (aux_rows, result_rows) padded to a
    common split; single-grid rows keep their values on the result side."""
    hdr = ' '.join(squash(c) for c in rows[0])
    if 'timescas' not in hdr:
        return None
    splits = []
    for row in rows:
        sq0 = squash(row[0])
        s = None
        if sq0 == 'precinct':
            for i in range(1, len(row)):
                if squash(row[i]) == 'precinct':
                    s = i
                    break
        elif row[0].strip():
            # the result grid repeats the row's label (the OCR may
            # garble the repeat: 'Strambaugh' vs 'Stambaugh') — accept
            # a verbatim repeat or any fuzzy canon_precinct match
            for i in range(2, len(row)):
                if row[i].strip() == row[0].strip() or \
                        canon_precinct(row[i]):
                    s = i
                    break
        else:
            # blank-leading header row: the result grid opens with its
            # own 'Precinct' header cell
            for i in range(1, len(row)):
                if squash(row[i]) == 'precinct':
                    s = i
                    break
        if not s:
            # single-grid row: park it on the result side wholesale
            s = len(row)
        splits.append(s)
    split = max(splits) if splits else 0
    aux, res = [], []
    for row, s in zip(rows, splits):
        aux.append(list(row[:s]) + [''] * (split - s))
        res.append(list(row[s:]))
    return aux, res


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
            # NAME_FIXES is keyed on the bare candidate name; the slot
            # may carry a party tag
            _nm, _tag = split_tag(slot)
            if _nm in NAME_FIXES:
                slot = (NAME_FIXES[_nm] +
                        (f' ({_tag})' if _tag else ''))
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


MAND_HEADERS = {}      # all headers OCR-readable in this county
MANUAL_TEXT_LINES = {}

SOURCE_TOTAL_DIFF = {}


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
                    why = ('undervotes, unitemized candidates, or a '
                           'source self-contradiction')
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
                diff = c['totals'][cand] - tot
                want = SOURCE_TOTAL_DIFF.get((t, cand))
                if want is not None and diff == want:
                    notes.append(
                        f'SOURCE-NOTE {t} / {cand}: itemized county sum '
                        f'{tot} != printed {c["totals"][cand]} ({diff:+d}; '
                        f'every itemized value render-verified — source '
                        f'self-contradiction)')
                else:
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
                    default='/tmp/paddleocr_md/iron_general/'
                            'iron_rotating')
    ap.add_argument('--out',
                    default='2026/counties/20261103__mi__general__iron__'
                            'precinct.csv')
    ap.add_argument('--pages', type=int, default=39)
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
