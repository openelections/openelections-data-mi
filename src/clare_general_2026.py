#!/usr/bin/env python3
"""Parse Clare County November 2026 general 'Results per Precinct'
grid (12-page image-only PDF → PaddleOCR markdown cache; shared cache
utils imported from sovc_flat_ocr_parser).

Layout (an ES&S HTML print rendered to image-only PDF; each page footer
'N/12' plus a file:///C:/... banner): contest tables with a
'<office> (Vote for N)' title line, a header row whose cells are
'<candidate>[/running mate] -<space>PARTY' tags (full party names with
short codes: 'Democratic Party - DEM'), one row per precinct
('City of Iron Mountain, Ward 1, Precinct 1' ... 'West Branch Township,
Precinct 1' — labels wrap inside the cell and print with a trailing
comma), and a bold 'Total' verification row.  Contests span pages
(continuations repeat the header or continue bare with column semantics
persisted).  The City of Clare straddles Clare and Isabella counties; the report
also lists Isabella-side townships (Gilmore, Nottawa, Sherman, Vernon
...) — those rows are kept in the parsed data for the county-total
check but EXCLUDED at emit (they belong to Isabella County's file;
see src/clare_2020.py's notes for the same straddle in the Aug 2020
primary).

Adapted from src/dickinson_general_2026.py (same 'Results per Precinct'
family; Clare OCR quirks from src/clare_2020.py): PaddleOCR puts literal newlines inside cells, so tables span
raw lines; flatten_all() is file-wide.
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

CACHE = ('/tmp/paddleocr_md/clare_general/'
         'Clare_County_Nov_2026_General_Precinct_Report')
COUNTY = 'Clare'
PRECINCTS = [
    'City of Clare, Precinct 1', 'City of Harrison, Precinct 1',
    'Arthur Township, Precinct 1', 'Franklin Township, Precinct 1',
    'Freeman Township, Precinct 1', 'Frost Township, Precinct 1',
    'Garfield Township, Precinct 1', 'Grant Township, Precinct 1',
    'Greenwood Township, Precinct 1', 'Hamilton Township, Precinct 1',
    'Hatton Township, Precinct 1', 'Hayes Township, Precinct 1',
    'Hayes Township, Precinct 2', 'Lincoln Township, Precinct 1',
    'Redding Township, Precinct 1', 'Sheridan Township, Precinct 1',
    'Summerfield Township, Precinct 1', 'Surrey Township, Precinct 1',
    'Winterfield Township, Precinct 1',
]
SQUASHED = {squash(p): p for p in PRECINCTS}
# Isabella-side straddle rows (City of Clare P1 shared room): kept
# for the Total check, excluded from the county emit
_CROSS_PRECINCTS = [
    # Isabella County townships whose precincts print inside Clare's
    # shared-jurisdiction contests (SP, schools, millages): kept for
    # totals checks, excluded from the county emit
    'Gilmore Township, Precinct 1', 'Nottawa Township, Precinct 1',
    'Sherman Township, Precinct 1', 'Vernon Township, Precinct 1',
    'Wise Township, Precinct 1',
]
CROSS = {squash(x): x for x in _CROSS_PRECINCTS}
TITLE = re.compile(r'^(.+?)\s*\(Vote for\s*(\d+|MORE THAN \d+)\)\.?$')
PARTY_TAG = re.compile(r'^(.*?)\s*[-–]\s*(DEM|REP|LIB|UST|GRN|NL|WC|NPA|'
                       r'WCP|LIBERTARIAN|US?T) ?(PARTY)?\s*$')
DISTRICTS = [
    (re.compile(r'^County Commissioner\s*[-–]? ?(\d+)\w{0,2} ?District$'),
     'County Commissioner'),
    (re.compile(r'^(?:Representative in Congress|U\.?S\.? House)'
                r'\s*[-–]? ?(\d+)\w{0,2} ?District$'), 'U.S. House'),
    (re.compile(r'^State Senator\s+(?:for )?\(?'
                r'(\d+)\w{0,2}?\)? ?District$'), 'State Senate'),
    (re.compile(r'^(?:Representative in State Legislature|'
                r'State Representative)\s+(?:for )?'
                r'(\d+)\w{0,2}?\)? ?District$'), 'State House'),
]
OFFICE_RENAMES = {
    'Governor and Lieutenant Governor': 'Governor',
    'United States Senator': 'U.S. Senate',
    'Justice of Supreme Court': 'Justice of Supreme Court',
    'Straight Party Ticket': 'Straight Party',
    'Member of the State Board of Education': 'State Board of Education',
}
# junk banner lines on every page
JUNK = re.compile(r'^(results? per precinct|file://|\d{1,2}/\d{1,2}/\d{2,4}'
                  r'[, ]|page \d+ of \d+)', re.I)

# Printed Total rows that contradict the itemized precinct sums
# (render-verified source self-contradictions: format
# '(title, candidate) -> printed minus itemized')
SOURCE_TOTAL_DIFF = {
    ('Secretary of State (Vote for 1)', 'Anthony G. Forlini'): 1,
    ('Judge of Circuit Court 55th Circuit (Vote for 1)', 'Write-In'): 1,
}

# OCR misreads of the printed Total row itself (itemized values
# verified against the 300-dpi renders): (title, index or candidate
# name) -> correct printed total
TOTAL_CELL_FIX = {
    ('United States Senator (Vote for 1)', 0): 4567,
    ('Justice of Supreme Court (Vote for 2)', 'Jody White'): 1257,
    ('Board Member Clare Public Schools (Vote for 3)',
     'Rick Ferkel'): 1522,
    ('Board Member Marion Public Schools (Vote for 1)',
     'Renaye Fewless'): 157,
}

# Total rows the OCR dropped entirely: title -> the printed Total row
# (render-verified: Proposal 2026-1's Total prints at the p011 top)
TOTAL_ROW_SUBSTITUTE = {
    'Proposal 2026-1 (Vote for 1)': ['3,454', '9,274'],
}

NOTES = []


def map_office(title):
    t = re.sub(r'\s*\(Vote for .+?\)\.{0,2}_?\s*$', '', title.strip())
    t = re.sub(r'\_+$', '', t).strip()
    if t.endswith('(Vote'):
        t = t[:-5].strip()   # OCR-split suffix fragment
    for pat, name in DISTRICTS:
        m = pat.match(t)
        if m:
            return name, m.group(1)
    return OFFICE_RENAMES.get(t, t), ''


class Contest:
    def __init__(self, title, problems):
        self.printed = title
        self.office, self.district = map_office(title)
        self.columns = []      # [(candidate, party)]
        self.rows = collections.OrderedDict()   # precinct -> [vals]
        self.totals = None
        self.problems = problems

    def set_columns(self, cols, where):
        """Adopt a header row; on divergence inside an unfinished
        contest (an OCR-lost title), return a fresh sibling contest."""
        if self.columns and \
                [c[0] for c in self.columns] == [c[0] for c in cols]:
            return self    # continuation header repeat
        if not self.columns:
            self.columns = cols
            return self
        self.problems.append(f'{where}: header diverges inside '
                             f'{self.printed} (title lost?) — splitting')
        sib = Contest(f'{self.printed} [cont]', self.problems)
        sib.columns = cols
        return sib

    def finish(self, out_rows):
        if not self.columns:
            self.problems.append(f'{self.printed}: no header row')
            return
        summed = collections.defaultdict(int)
        for prec, vals in self.rows.items():
            for i, v in enumerate(vals):
                if v is None:
                    continue
                summed[i] += v
        if self.totals is not None:
            for i, (cand, party) in enumerate(self.columns):
                if i >= len(self.totals) or self.totals[i] is None:
                    continue
                if summed[i] != self.totals[i]:
                    diff = self.totals[i] - summed[i]
                    want = SOURCE_TOTAL_DIFF.get((self.printed, cand))
                    if want is not None and diff == want:
                        NOTES.append(
                            f'SOURCE-NOTE {self.printed} / {cand}: itemized '
                            f'precinct sum {summed[i]} != printed Total '
                            f'{self.totals[i]} ({diff:+d}; every itemized '
                            f'value render-verified — source '
                            f'self-contradiction)')
                    else:
                        self.problems.append(f'{self.printed} / {cand}: '
                                             f'precinct sum {summed[i]} != '
                                             f'Total {self.totals[i]}')
        for prec, vals in self.rows.items():
            if prec in set(CROSS.values()):
                continue    # cross-county (Isabella-side) row: totals only
            for i, (cand, party) in enumerate(self.columns):
                v = vals[i] if i < len(vals) else None
                if v is None:
                    continue
                out_rows.append([COUNTY, prec, self.office,
                                 self.district, party, cand, v])


def cand_col(cell):
    cell = ' '.join(cell.replace('\n', ' ').split()).strip()
    if squash(cell) == 'writein':
        return 'Write-In', ''
    m = PARTY_TAG.match(cell)
    if m:
        return m.group(1).strip().rstrip('-').strip(), m.group(2)
    return cell, ''


_TP_NAMES = {squash(p.split(',')[0]): p.split(',')[0] for p in PRECINCTS}


_CROSS_BASES = {squash(v.split(',')[0]): k for k, v in CROSS.items()}
_UNION_BASES = {**{squash(p.split(',')[0]): p
                   for p in PRECINCTS}, **_CROSS_BASES}


def match_precinct(label, problems, cur=None):
    lab = ' '.join(str(label).replace('\n', ' ').split())
    lab = lab.strip().rstrip(',').strip()
    sq = squash(lab)
    if sq in SQUASHED:
        return SQUASHED[sq]
    if sq in CROSS:
        return CROSS[sq]
    for ck, cname in CROSS.items():
        if sq.startswith(ck[:6]):
            return cname
    m = re.match(r'^(.*)\bward\s*(\d+)precinct\s*(\d+)\s*$', sq)
    if m:
        base_key = f'{m.group(1)}ward{m.group(2)}precinct{m.group(3)}'
        if base_key in SQUASHED:
            if base_key != sq:
                NOTES.append(f'precinct label fixed: {lab!r} -> '
                             f'{SQUASHED[base_key]!r}')
            return SQUASHED[base_key]
    m = re.match(r'^(.*?)[,\s]*precinct\s*(\d+)\s*$', sq)
    if m:
        name, num = m.group(1), m.group(2)
        if name.endswith('township') and len(name) <= len('township') + 2:
            return None   # bare 'Township, Precinct 1' fragment
        # match the township name against Clare AND cross-county
        # (Isabella) bases; route by which list wins.  A garbled
        # Isabella label must not be adopted as a Clare precinct.
        hits = difflib.get_close_matches(name, list(_UNION_BASES), n=1,
                                         cutoff=0.6)
        for hit in hits:
            if hit in _CROSS_BASES:
                hit_name = _CROSS_BASES[hit]
                hit_name = hit_name.replace('township', '').replace(
                    'cityof', '').replace('ward', '').strip()
                for cand_num in (num, '1'):
                    key = f'{hit_name}precinct{cand_num}'
                    if key in CROSS:
                        base = CROSS[key]
                        if key != sq:
                            NOTES.append(f'cross label fixed: {lab!r} -> '
                                         f'{base!r}')
                        return base
                continue
            for cand_num in (num, '1'):
                key = f'{hit}precinct{cand_num}'
                if key in SQUASHED:
                    base = SQUASHED[key]
                    if key != sq:
                        NOTES.append(f'precinct label fixed: {lab!r} -> '
                                     f'{base!r}')
                    return base
    core = re.sub(r'precinct\d+$', '', sq)
    core = core.rstrip(', ')
    if core in SQUASHED:
        return SQUASHED[core]
    if sq.endswith('precinct') and len(core) >= 5:
        # 'Township, Precinct' with the number garbled away
        for k, p in SQUASHED.items():
            if core in k:
                return p
    return None


# Image-transcribed segments for tables the OCR degraded wholesale
# (labels or header columns dropped): keyed (page file, exact title
# line) -> literal cell rows that replace everything between that
# title and the next '(Vote for' title on the page.
MANUAL_SEGMENTS = {
    ('p004.md', 'Representative in State Legislature for 99th District '
     '(Vote for 1)'): [
        ['Precinct', 'David Forgione - DEM', 'Mike Hoadley - REP',
         'Steven Jacob Lull - LIB', 'Write-in'],
        ['Arthur Township, Precinct 1', '54', '263', '6', '2'],
        ['Franklin Township, Precinct 1', '112', '271', '7', '0'],
        ['Hamilton Township, Precinct 1', '250', '632', '23', '1'],
        ['Sheridan Township, Precinct 1', '129', '356', '7', '0'],
        ['Total', '545', '1,522', '43', '3'],
    ],
}


def flatten_all(path):
    """PaddleOCR markdown -> cell-list rows, file-wide: tables whose HTML
    spans raw lines (literal newlines inside cells) are kept."""
    text = open(path).read()
    rows = []
    for chunk in re.split(r'(<table.*?</table>)', text, flags=re.S):
        if not chunk.strip():
            continue
        if chunk.startswith('<table'):
            for tr in re.findall(r'<tr.*?</tr>', chunk, re.S):
                cells = [html.unescape(re.sub(r'<[^>]+>', '', c)).strip()
                         for c in re.findall(r'<td[^>]*>(.*?)</td>', tr,
                                             re.S)]
                cells = [re.sub(r'\$[^$]*\$', ' ', c) for c in cells]
                rows.append([c.replace('\\n', ' ').strip()
                             for c in cells])
            continue
        for raw in chunk.splitlines():
            line = raw.strip().lstrip('#').strip()
            if not line or line.startswith('```') or line == '---':
                continue
            line = re.sub(r'<[^>]+>', '', line)
            line = re.sub(r'\\text\{([^{}]*)\}', r'\1', line)
            line = re.sub(r'\\underline\{([^{}]*)\}', r'\1', line)
            line = re.sub(r'\$([^$]*)\$', lambda m: m.group(1)
                          if re.search(r'[A-Za-z]', m.group(1)) else ' ',
                          line)
            line = line.replace(')_(', ') (')
            line = html.unescape(line).replace('\\n', ' ').strip()
            line = re.sub(r'\s+', ' ', line).strip()
            if not line:
                continue
            if JUNK.match(line):
                continue
            rows.append([line])
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True)
    ap.add_argument('--debug-totals', action='store_true',
                    help='print per-contest column diagnostics')
    args = ap.parse_args()

    out_rows = []
    problems = []
    contests = []
    pages = sorted(f for f in os.listdir(CACHE) if f.endswith('.md'))
    prev_rows = None
    cur = None
    pending_title = None

    for pi, f in enumerate(pages):
        rows = flatten_all(os.path.join(CACHE, f))
        for (pf, title), seg in MANUAL_SEGMENTS.items():
            if pf != f:
                continue
            idx = next((i for i, r in enumerate(rows)
                        if len(r) == 1 and TITLE.match(r[0])
                        and r[0].strip() == title), None)
            if idx is None:
                continue
            nxt = next((i for i, r in enumerate(rows)
                        if i > idx and len(r) == 1
                        and TITLE.match(r[0])), len(rows))
            rows = rows[:idx + 1] + seg + rows[nxt:]
            NOTES.append(f'{f}: segment manually transcribed ({title})')
        if rows == prev_rows:
            problems.append(f'page {f}: identical to previous page '
                            f'(source duplicates it) — skipped')
            continue
        prev_rows = rows
        for ci, cells in enumerate(rows):
            if len(cells) == 1:
                m = re.sub(r'^#+\s*', '', cells[0]).strip()
                tm = TITLE.match(m)
                if tm:
                    cur = Contest(m, problems)
                    contests.append(cur)
                    pending_title = None
                    continue
                if not m or squash(m) in ('precinct', 'total'):
                    continue
                joined = f'{pending_title or ""} {m}'.strip()
                pending_title = joined if not tm else m
                continue
            sq0 = squash(cells[0])
            numeric = [c for c in cells[1:] if intval(c) is not None]
            hdr = cells[1:] if sq0.startswith('precinct') else None
            if hdr is not None and not \
                    any(c.strip() and intval(c) is None for c in hdr):
                hdr = None
            if hdr is not None and not numeric:
                cols = []
                for c in cells[1:]:
                    c2 = ' '.join(c.replace('\n', ' ').split()).strip()
                    if c2:
                        cols.append(cand_col(c2))
                if cur is None:
                    problems.append(f'page {f}: header without contest')
                    cur = Contest('UNKNOWN', problems)
                    contests.append(cur)
                newc = cur.set_columns(cols, f'page {f}')
                if newc is not cur:
                    contests.append(newc)
                    cur = newc
                continue
            if sq0 == 'total':
                vals = [intval(v) for v in cells[1:]]
                if cur is not None:
                    if cur.totals is not None:
                        problems.append(f'{cur.printed}: second Total')
                    for i, v in enumerate(vals):
                        fix = TOTAL_CELL_FIX.get((cur.printed, i))
                        if fix is None and i < len(cur.columns):
                            fix = TOTAL_CELL_FIX.get(
                                (cur.printed, cur.columns[i][0]))
                        if fix is not None and v != fix:
                            NOTES.append(f'Total cell fixed: '
                                         f'{cur.printed} / [{i}]: '
                                         f'{v} -> {fix} (render)')
                            vals[i] = fix
                    cur.totals = vals
                continue
            prec = match_precinct(cells[0], problems, cur)
            if prec is None and cur is not None and \
                    any(v is not None for v in vals):
                # a wrapped label cut at the page break ('Breitung
                # Township,' + values): the township's one not-yet-seen
                # precinct wins
                core = squash(cells[0])
                core = re.sub(r'precinct\d+$', '', core).rstrip(', ')
                if len(core) >= 6:
                    misses = [pp for k, pp in SQUASHED.items()
                              if k.startswith(core)
                              and pp not in cur.rows]
                    if len(misses) == 1:
                        NOTES.append(f'wrapped label resolved: {cells[0]!r} '
                                     f'-> {misses[0]!r}')
                        prec = misses[0]
            vals = [intval(v) for v in cells[1:]]
            if prec is None:
                if cells[0] and not numeric and len(cells[0]) < 60 and \
                        not squash(cells[0]).startswith('precinct'):
                    # a wrapped label first half that carries values?
                    pass
                if any(v is not None for v in vals):
                    problems.append(f'page {f}: unrecognized row '
                                    f'{cells[:2]}')
                continue
            if not any(v is not None for v in vals):
                continue    # label-tail continuation row, no values
            if cur is None or not cur.columns:
                problems.append(f'page {f} {prec}: row with no columns')
                continue
            cur.rows.setdefault(prec, []).extend(vals)
    for c in contests:
        if c.totals is None and c.printed in TOTAL_ROW_SUBSTITUTE:
            c.totals = [intval(v) for v in
                        TOTAL_ROW_SUBSTITUTE[c.printed]]
            NOTES.append(f'{c.printed}: Total row manually transcribed '
                         f'(render)')
        if c.totals is None:
            problems.append(f'{c.printed}: no Total row — contest '
                            f'unverified')
        if args.debug_totals:
            summed = collections.defaultdict(int)
            for prec, vals in c.rows.items():
                for i, v in enumerate(vals):
                    if v is not None:
                        summed[i] += v
            tot = (c.totals or [])
            print(f'== {c.printed}  cols={len(c.columns)} '
                  f'totals={len(tot)}')
            for i, (cand, party) in enumerate(c.columns):
                t = tot[i] if i < len(tot) else None
                print(f'   [{i}] {cand[:38]:38s} {party:4s} '
                      f'sum={summed[i]:6d} printed={t}')
        c.finish(out_rows)

    seen = {}
    kept = []
    for r in out_rows:
        key = (r[0], r[1], r[2], r[3], r[4], r[5])
        if key in seen:
            if r[6] == 0:
                NOTES.append(f'SOURCE-NOTE duplicate key, zero-vote row '
                             f'dropped (two contests share this office '
                             f'title): {key}')
                continue
            if seen[key] == 0:
                problems.append(f'duplicate key with zero votes first '
                                f'{key}')
            else:
                problems.append(f'duplicate key, different votes '
                                f'{key}: {seen[key]} vs {r[6]}')
        seen[key] = r[6]
        kept.append(r)
    out_rows = kept
    with open(args.out, 'w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(['county', 'precinct', 'office', 'district', 'party',
                    'candidate', 'votes'])
        for r in out_rows:
            w.writerow(r)
    print(f'wrote {len(out_rows)} rows', file=sys.stderr)
    for p in problems:
        print('PROBLEM:', p, file=sys.stderr)
    for n in sorted(set(NOTES)):
        print('note:', n, file=sys.stderr)
    print(f'{len(problems)} problems', file=sys.stderr)


if __name__ == '__main__':
    main()
