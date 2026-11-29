#!/usr/bin/env python3
"""Parse Dickinson County November 2026 general 'Results per Precinct'
grid (10-page image-only PDF → PaddleOCR markdown cache; shared cache
utils imported from sovc_flat_ocr_parser).

Layout (an ES&S HTML print rendered to image-only PDF; each page footer
'N/10' plus a file:///C:/... banner): contest tables with a
'<office> (Vote for N)' title line, a header row whose cells are
'<candidate>[/running mate] -<space>PARTY' tags (full party names with
short codes: 'Democratic Party - DEM'), one row per precinct
('City of Iron Mountain, Ward 1, Precinct 1' ... 'West Branch Township,
Precinct 1' — labels wrap inside the cell and print with a trailing
comma), and a bold 'Total' verification row.  Contests span pages
(continuations repeat the header or continue bare with column semantics
persisted).  One cross-county row prints as the last precinct:
'Faithorn Township, Precinct 1 (Menominee County)' — excluded from the
county file but kept in the parsed rows for the county-total check.

Adapted from src/tuscola_general_2026.py (same 'Results per Precinct'
family): PaddleOCR puts literal newlines inside cells, so tables span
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

CACHE = ('/tmp/paddleocr_md/dickinson_general/'
         'Dickinson_County_Nov_2026_General_Precinct_Results')
COUNTY = 'Dickinson'
PRECINCTS = [
    'City of Iron Mountain, Ward 1, Precinct 1',
    'City of Iron Mountain, Ward 2, Precinct 2',
    'City of Iron Mountain, Ward 3, Precinct 3',
    'City of Kingsford, Precinct 1', 'City of Kingsford, Precinct 2',
    'City of Norway, Precinct 1', 'Breen Township, Precinct 1',
    'Breitung Township, Precinct 1', 'Breitung Township, Precinct 2',
    'Breitung Township, Precinct 3', 'Felch Township, Precinct 1',
    'Norway Township, Precinct 1', 'Sagola Township, Precinct 1',
    'Waucedah Township, Precinct 1', 'West Branch Township, Precinct 1',
]
SQUASHED = {squash(p): p for p in PRECINCTS}
# cross-county rows: kept for the Total check, excluded from emit
CROSS = {
    'faithorntownshipprecinct1':
        'Faithorn Township, Precinct 1 (Menominee County)',
}
TITLE = re.compile(r'^(.+?)\s*\(Vote for\s*(\d+|MORE THAN \d+)\)\.?$')
PARTY_TAG = re.compile(r'^(.*?)\s*[-–]\s*(DEM|REP|LIB|UST|GRN|NL|WC|NPA|'
                       r'WCP|LIBERTARIAN|US?T) ?(PARTY)?\s*$')
DISTRICTS = [
    (re.compile(r'^County Commissioner\s*[-–]? ?(\d+)\w{0,2} ?District$'),
     'County Commissioner'),
    (re.compile(r'^(?:Representative in Congress|U\.?S\.? House)'
                r'\s*[-–]? ?(\d+)\w{0,2} ?District$'), 'U.S. House'),
    (re.compile(r'^State Senator\s*[-–]? ?(\d+)\w{0,2} ?District$'),
     'State Senate'),
    (re.compile(r'^(?:Representative in State Legislature|'
                r'State Representative)\s*[-–]? ?(\d+)\w{0,2} ?District$'),
     'State House'),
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

# Printed Total rows that contradict the itemized precinct sums —
# verified cell-by-cell against the page renders (p003: all 15 Barr
# values confirmed; the printed Total is 50 higher than they sum).
SOURCE_TOTAL_DIFF = {
    ('Representative in Congress 1st District (Vote for 1)',
     'Callie Barr'): 50,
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
            if prec in CROSS.values() or prec.lower().startswith(
                    'faithorn'):
                continue    # cross-county row: verification only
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


def match_precinct(label, problems, cur=None):
    lab = ' '.join(str(label).replace('\n', ' ').split())
    lab = lab.strip().rstrip(',').strip()
    sq = squash(lab)
    if sq.startswith('faitho'):
        return CROSS['faithorntownshipprecinct1']
    if sq in SQUASHED:
        return SQUASHED[sq]
    if sq in CROSS:
        return CROSS[sq]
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
        hits = difflib.get_close_matches(name, list(_TP_NAMES), n=1,
                                         cutoff=0.6)
        for hit in hits:
            for cand_num in (num, '1'):
                key = f'{hit}precinct{cand_num}'
                if key in SQUASHED:
                    base = SQUASHED[key]
                    if key != sq:
                        NOTES.append(f'precinct label fixed: {lab!r} -> '
                                     f'{base!r}')
                    return base
    # ward rows: 'City of Iron Mountain Ward 3 Precinct 1'-style splits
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
        if c.totals is None:
            problems.append(f'{c.printed}: no Total row — contest '
                            f'unverified')
        c.finish(out_rows)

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
