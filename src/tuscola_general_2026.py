#!/usr/bin/env python3
"""Parse Tuscola County November 2026 general 'Results per Precinct'
Canvass-of-votes-cast grid (18-page image-only scan → PaddleOCR markdown
cache; shared cache utils imported from sovc_flat_ocr_parser).

Layout: page 0 is the canvass cover; page 1 opens with 'Results per
Precinct / Tuscola November2026 General / Official' then contest
tables:  '<office> (Vote for N)' title line, a header row whose cells
are '<candidate> - PARTY' tags (or a bare 'Write-in'), one row per
precinct ('Akron Township, Precinct 1' ... 'Wisner Township, Precinct
1', 26 precincts; district and local offices list only their own
precinct subset), and a 'Total' verification row.  Tables split across
pages: continuations repeat the header (Attorney General) or continue
bare (Governor, Regent) with column semantics persisted; the source's
final page duplicates page 17 verbatim (row-identical → skipped).

Districts live in titles ('County Commissioner - 1st District' etc)
and fill the district column.  No turnout tables exist in this report,
so no Ballots Cast / Registered Voters rows are emitted.  Party tags
come from header cells; the generic Write-in column emits candidate
'Write-In'.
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

CACHE = ('/tmp/paddleocr_md/Tuscola_Nov_2026_Results_Per_Precinct/'
         'Tuscola_County_Nov_2026_General_Precinct_Report_Official')
# OCR digit fix, verified against the page render (p007: '190', OCR '180')
VALUE_FIX = {
    ('Regent of the University of Michigan', 'Amir Makled',
     'Arbela Township, Precinct 2'): 190,
}
PRECINCTS = [
    'Akron Township, Precinct 1', 'Almer Charter Township, Precinct 1',
    'Arbela Township, Precinct 1', 'Arbela Township, Precinct 2',
    'Caro City, Precinct 1', 'Columbia Township, Precinct 1',
    'Dayton Township, Precinct 1', 'Denmark Township, Precinct 1',
    'Elkland Township, Precinct 1', 'Ellington Township, Precinct 1',
    'Elmwood Township, Precinct 1', 'Fairgrove Township, Precinct 1',
    'Fremont Township, Precinct 1', 'Gilford Township, Precinct 1',
    'Indianfields Township, Precinct 1', 'Juniata Township, Precinct 1',
    'Kingston Township, Precinct 1', 'Koylton Township, Precinct 1',
    'Millington Township, Precinct 1', 'Novesta Township, Precinct 1',
    'Tuscola Township, Precinct 1', 'Vassar City, Precinct 1',
    'Vassar Township, Precinct 1', 'Watertown Township, Precinct 1',
    'Wells Township, Precinct 1', 'Wisner Township, Precinct 1',
]
SQUASHED = {squash(p): p for p in PRECINCTS}
TITLE = re.compile(r'^(.+?)\s*\(Vote for\s*(\d+|MORE THAN \d+)\)$')
PARTY_TAG = re.compile(r'^(.*) - (DEM|REP|LIB|UST|GRN|NL|WC|NPA|WCP)$')
DISTRICTS = [
    (re.compile(r'^County Commissioner\s*[-–]? ?(\d+)\w{0,2} ?District$'),
     'County Commissioner'),
    (re.compile(r'^(?:Representative in Congress|U\.?S\.? House)'
                r'\s*[-–] ?(\d+)\w{0,2} ?District$'), 'U.S. House'),
    (re.compile(r'^State Senator\s*[-–]? ?(\d+)\w{0,2} ?District$'),
     'State Senate'),
    (re.compile(r'^State Representative\s*[-–]? ?(\d+)\w{0,2} ?District$'),
     'State House'),
]
OFFICE_RENAMES = {
    'Governor and Lieutenant Govenor': 'Governor',
    'Governor and Lieutenant Governor': 'Governor',
    'United States Senator': 'U.S. Senate',
    'Straight Party Ticket': 'Straight Party',
}


def map_office(title):
    t = re.sub(r'\s*\(Vote for .*\)$', '', title.strip()).strip()
    if 'Sebewalng' in t:
        NOTES.append(f'office title fixed: {t!r}: Sebewalng -> Sebewaing '
                     f'(render)')
        t = t.replace('Sebewalng', 'Sebewaing')
    for pat, name in DISTRICTS:
        m = pat.match(t)
        if m:
            return name, m.group(1)
    return OFFICE_RENAMES.get(t, t), ''


class Contest:
    def __init__(self, title, problems):
        self.value_fix_note = False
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
        fixed = {}      # (prec, i) -> value, after value-fixes
        for prec, vals in self.rows.items():
            for i, v in enumerate(vals):
                if v is None:
                    continue
                if i < len(self.columns):
                    cand = self.columns[i][0]
                    nv = VALUE_FIX.get((self.office, cand, prec), v)
                    if nv != v:
                        NOTES.append(f'value fix: {self.office} / {cand} / '
                                     f'{prec}: {v} -> {nv} (render)')
                        v = nv
                        fixed[(prec, i)] = nv
                summed[i] += v
        if self.totals is not None:
            for i, (cand, party) in enumerate(self.columns):
                if i >= len(self.totals) or self.totals[i] is None:
                    continue
                if summed[i] != self.totals[i]:
                    self.problems.append(f'{self.printed} / {cand}: '
                                         f'precinct sum {summed[i]} != '
                                         f'Total {self.totals[i]}')
        for prec, vals in self.rows.items():
            for i, (cand, party) in enumerate(self.columns):
                v = vals[i] if i < len(vals) else None
                if v is None:
                    continue
                v = VALUE_FIX.get((self.office, cand, prec), v)
                out_rows.append(['Tuscola', prec, self.office,
                                 self.district, party, cand, v])


def cand_col(cell):
    cell = ' '.join(cell.replace('\n', ' ').split()).strip()
    if squash(cell) == 'writein':
        return 'Write-In', ''
    m = PARTY_TAG.match(cell)
    if m:
        return m.group(1).strip(), m.group(2)
    return cell, ''


_TP_NAMES = {squash(p.split(',')[0]): p.split(',')[0] for p in PRECINCTS}


def match_precinct(label, problems):
    global NOTES
    lab = ' '.join(str(label).replace('\n', ' ').split())
    lab = lab.strip().rstrip(',').strip()
    sq = squash(lab)
    if sq in SQUASHED:
        return SQUASHED[sq]
    m = re.match(r'^(.*?)[,\s]*Precinct\s*(\d+)\s*$', lab, re.I)
    if m:
        name, num = squash(m.group(1)), m.group(2)
        hits = difflib.get_close_matches(name, list(_TP_NAMES), n=1,
                                         cutoff=0.6)
        if hits and name in ('koyiton', hits[0]) or hits:
            base = SQUASHED[f'{hits[0]}precinct{num}']
            if hits[0] != squash(m.group(1)):
                NOTES.append(f'precinct label fixed: {lab!r} -> {base!r}')
            return base
    core = re.sub(r'precinct\d*$', '', sq)
    if len(core) >= 5:
        for k, p in SQUASHED.items():
            if core in k or k in sq and sq.rstrip('12') != sq:
                return p
    return None


NOTES = []


def flatten_all(path):
    """PaddleOCR markdown -> cell-list rows, but file-wide: tables whose
    HTML spans raw lines (literal newlines inside cells) are kept — the
    shared per-line flatten() drops them."""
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
            if line:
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
                junk = []
                for c in cells[1:]:
                    c2 = ' '.join(c.replace('\n', ' ').split()).strip()
                    if not c2:
                        junk.append(c2)
                    else:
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
            prec = match_precinct(cells[0], problems)
            vals = [intval(v) for v in cells[1:]]
            if not any(v is not None for v in vals):
                continue    # label-tail continuation row, no values
            if prec is None:
                continue
                problems.append(f'page {f}: unrecognized row {cells[:2]}')
                continue
            if cur is None or not cur.columns:
                problems.append(f'page {f} {prec}: row with no columns')
                continue
            if prec in cur.rows:
                problems.append(f'{cur.printed} / {prec}: duplicate row '
                                f'(values {vals} vs {cur.rows[prec]})')
            cur.rows.setdefault(prec, []).extend(vals)
    for c in contests:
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
