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
    # SoS chunk A (p7): DEM (1,209) then REP (1,828)
    (7, 0): ['Garlin Gilchrist II (DEM)'],
    (7, 1): ['Anthony G. Forlini (REP)'],
    # Attorney General (p9): DEM 1,145 then REP 1,850
    (9, 0): ['Eli Savit (DEM)'],
    (9, 1): ['Doug Lloyd (REP)'],
    # United States Senator (p11, manual transcription): two columns
    (11, 0): ['Abdul El-Sayed (DEM)', 'Mike Rogers (REP)'],
    # Trustee of Michigan State University chunk B TV/WI (p26, OCR lost
    # the table entirely; transcribed from the page image)
    (26, 0): ['Yaz Ozbek (WC)', 'TV', 'Unresolved Write-In'],
    # State Senator 38th (p15)
    (15, 0): ['Kelli J. Van Ginhoven (DEM)'],
    (15, 1): ['David Preston (REP)'],
    # State Senator 38th chunk B (p16)
    (16, 0): ['Sara Cambensy (NPA)'],
    # Regent (p22): two value columns per glued row
    (22, 0): ['Paul Brown (DEM)', 'Amir Makled (DEM)'],
    # Trustee of Michigan State University (p24): two value columns
    (24, 0): ['Brianna Scott (DEM)', 'Kelly Tebay Zemke (DEM)'],
    # County Prosecuting Attorney PT (p30): [cand, TV, WI]
    (30, 0): ['Rudolph Pertials (DEM)', 'TV', 'Unresolved Write-In'],
    # Justice of Supreme Court (p43): one candidate per glued block
    (43, 0): ['Megan Kathleen Cavanaugh'],
    (43, 1): ['Noah P. Hood'],
    # Judge of Court of Appeals 4th District (p45)
    (45, 0): ['Michael J. Kelly'],
    (45, 1): ['Allie Greenleaf Maldonado'],
    # Gogebic-Ontonagon ISD Board Member (p48): [cand, cand, TV]
    (48, 0): ['Bill Steiger', 'Carol A. Yakovich', 'TV'],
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
        if not glued and body[0].strip() == 'Precinct':
            # a bare header fragment between table sides
            continue
        is_aux = any('timescas' in squash(l) or
                     squash(l).startswith('timescas') for l in body) or \
            (not glued and False)
        if not glued and body[0].strip() == 'Precinct':
            continue
        if is_aux:
            precinct = None
            for line in body:
                sq = squash(line)
                lbl, nums = split_flat(line)
                if sq in COUNTY_LABELS:
                    precinct = None
                    continue
                p = canon_precinct(lbl)
                if p:
                    precinct = p
                    continue
                mm = re.match(r'^(\d[\d,]*)\s+(\d[\d,]*)$', line.strip())
                if not mm:
                    mm = re.match(r'^(\d[\d,]*)$', line.strip())
                if mm and precinct:
                    if mm.group(1) and mm.group(2) if mm.lastindex == 2 \
                            else False:
                        pass
                if mm and precinct:
                    try:
                        a, b = mm.group(1), mm.group(2)
                    except (AttributeError, IndexError):
                        continue
                    aux_pairs[precinct] = (num(a), num(b))
            continue
        slots = MAND_HEADERS.get((page, r_i))
        data, totals = {}, {}
        precinct = None
        for line in body:
            sq = squash(line)
            if sq in COUNTY_LABELS:
                kind = COUNTY_LABELS[sq]
                precinct = None
                _lbl, nums = split_row_value(line)
                if kind == 'county_total' and nums:
                    totals.update({slot: (num(nums[k])
                                          if k < len(nums) else 0)
                                   for k, slot in enumerate(slots or [])})
                continue
            lbl, nums = split_flat(line)
            p = canon_precinct(lbl)
            if p and nums and slots:
                data.setdefault(p, {}).update(
                    {slot: (num(nums[k]) if k < len(nums) else 0)
                     for k, slot in enumerate(slots)})
        if slots:
            results.append((r_i, slots, data, totals))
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
            if slot == 'TV':
                if precinct in current['tv'] and \
                        current['tv'][precinct] != v:
                    problems.append(
                        f'{where}: {precinct} TV {v} != {current["tv"][precinct]}')
                current['tv'][precinct] = v
            elif slot == 'WI':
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
    # p26: the OCR page carries no table/text; from the page image
    26: [
        'Precinct',
        'County',
        'Ontonagon County',
        'Michigan',
        'Bergland Township, Precinct 1 497 0',
        'Bohemia Township, Precinct 97 0',
        'Carp Lake Township, Precinct 608 0',
        'Greenland Township, Precinct 552 0',
        'Haight Township, Precinct 210 0',
        'Interior Township, Precinct 282 0',
        'Matchwood Township, Precinct 101 0',
        'McMillan Township, Precinct 423 0',
        'Ontonagon Township, Precinct 2,098 2',
        'Rockland Township, Precinct 183 0',
        'Stannard Township, Precinct 649 0',
        'Ontonagon County Michigan - Total 30 5,700 2',
    ],
    11: [
        'County',
        'Ontonagon County',
        'Michigan',
        'Bergland Township, Precinct 92 184',
        'Bohemia Township, Precinct 20 27',
        'Carp Lake Township, Precinct 139 180',
        'Greenland Township, Precinct 98 194',
        'Haight Township, Precinct 38 73',
        'Interior Township, Precinct 54 93',
        'Matchwood Township, Precinct 17 36',
        'McMillan Township, Precinct 102 132',
        'Ontonagon Township, Precinct 452 666',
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
        for p in sorted(precincts):
            csum = sum(c['cands'][cand].get(p, 0) for cand in c['cands'])
            wi = c['wi'].get(p, 0)
            tv = c['tv'].get(p)
            if tv is None:
                problems.append(f'{t} / {p}: no Total Votes cell')
            elif csum != tv:
                problems.append(f'{t} / {p}: candidate sum {csum} != TV {tv}')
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
