#!/usr/bin/env python3
"""Parse Sanilac County November 2026 general 'Results per Precinct'
(unofficial HTML export, 102 tables: a cover block + one <table> per
contest, each preceded by <h2 class="contest"> TITLE (Vote for N)).

Table shape: header row 'Precinct | <candidate> - TAG | ... | <name>
| Write-in', one row per precinct ('City of Brown City, Precinct 1'
..., 'Multi-precinct Collection' aggregate), and a <tr class=total>
'Total ...' verification row.  Rows with the same label repeat across
tables (one per contest).  The generic 'Write-in' column emits a
Write-In row only when >0; NAMED write-in columns are ordinary
candidates (as printed).

Checks: every table's per-column sums equal its printed Total row.
"""
import argparse
import collections
import csv
import html
import re
import sys

CAND = re.compile(r'^(.*) - (DEM|REP|LIB|UST|GRN|NL|WC|NPA)$')
DISTRICTS = [
    (re.compile(r'^Representative in Congress (\d+)(?:st|nd|rd|th) '
                r'District$'), 'U.S. House'),
    (re.compile(r'^State Senator (\d+)(?:st|nd|rd|th) District$'),
     'State Senate'),
    (re.compile(r'^Representative in State Legislature '
                r'(\d+)(?:st|nd|rd|th) District$'), 'State House'),
]
RENAMES = {
    'Governor and Lieutenant Governor': 'Governor',
    'United States Senator': 'U.S. Senate',
    'Straight Party Ticket': 'Straight Party',
}


def map_office(title):
    t = re.sub(r'\s*\(Vote for .*\)$', '', ' '.join(title.split()))
    t = re.sub(r'\s+', ' ', t).strip()
    for pat, name in DISTRICTS:
        m = pat.match(t)
        if m:
            return name, m.group(1)
    return RENAMES.get(t, t), ''


def cell(t):
    return ' '.join(html.unescape(re.sub(r'<[^>]+>', '', t)).split())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('html')
    ap.add_argument('--county', required=True)
    ap.add_argument('--out', required=True)
    args = ap.parse_args()

    src = open(args.html, encoding='utf-8', errors='replace').read()
    tables = re.findall(r'<table.*?</table>', src, re.S)
    titles = [' '.join(cell(x).split())
              for x in re.findall(r'<h2 class="contest">(.*?)</h2>',
                                  src, re.S)]

    def rows_of(table):
        out = []
        for tr in re.findall(r'<tr.*?</tr>', table, re.S):
            cells = [cell(c) for c in
                     re.findall(r'<td[^>]*>(.*?)</td>', tr, re.S)]
            if cells:
                out.append(cells)
        return out

    # pair each title with the table that follows it, in order
    t_pos = [src.find(f'<h2 class="contest">{t0}</h2>')
             for t0 in re.findall(r'<h2 class="contest">(.*?)</h2>', src,
                                  re.S)]
    out_rows = []
    problems = []
    seen_precincts = collections.Counter()
    for k, title in enumerate(titles):
        if t_pos[k] > len(src):
            continue
        # the first table whose position is AFTER this title's position
        tab = None
        for t in tables:
            pos = src.find(t, t_pos[k])
            if pos >= 0:
                tab = t
                break
        if tab is None:
            problems.append(f'{title}: no table follows')
            continue
        rws = rows_of(tab)
        hdr = rws[0]
        if not hdr or hdr[0] != 'Precinct':
            problems.append(f'{title}: table has no header row ({hdr[:2]})')
            continue
        cols = []
        for c in hdr[1:]:
            c = ' '.join(c.split())
            m = CAND.match(c)
            if m:
                cols.append((m.group(1).strip(), m.group(2), False))
            elif c == 'Write-in':
                cols.append(('Write-In', '', True))
            else:
                cols.append((c, '', False))
        office, district = map_office(title)
        sums = [0] * len(cols)
        totals = None
        rows = collections.OrderedDict()
        for r in rws[1:]:
            label = ' '.join(r[0].split())
            vals = [int(v.replace(',', '')) for v in r[1:]]
            if len(vals) != len(cols):
                problems.append(f'{title} / {label}: {len(vals)} cells '
                                f'expected {len(cols)}')
                continue
            if label == 'Total':
                totals = vals
                continue
            key = 'Multi-precinct Collection' if \
                label.startswith('Multi-precinct') else label
            rows[key] = vals
            seen_precincts[key] += 1
            for i, v in enumerate(vals):
                sums[i] += v
        if totals is None:
            problems.append(f'{title}: no Total row')
        else:
            for i, (cand, _, _) in enumerate(cols):
                if sums[i] != totals[i]:
                    problems.append(f'{title} / {cand}: precinct sum '
                                    f'{sums[i]} != Total {totals[i]}')
        for key, vals in rows.items():
            for i, (cand, party, is_wi) in enumerate(cols):
                v = vals[i]
                if is_wi:
                    if v > 0:
                        out_rows.append([args.county, key, office, district,
                                         '', 'Write-In', v])
                    continue
                out_rows.append([args.county, key, office, district, party,
                                 cand, v])
    with open(args.out, 'w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(['county', 'precinct', 'office', 'district', 'party',
                    'candidate', 'votes'])
        for r in out_rows:
            w.writerow(r)
    dups = {k: n for k, n in seen_precincts.items() if n > 1}
    print(f'wrote {len(out_rows)} rows to {args.out}', file=sys.stderr)
    if dups:
        print(f'note: labels in >1 table: {len(dups)}', file=sys.stderr)
    for p in problems:
        print('PROBLEM:', p, file=sys.stderr)
    print(f'{len(problems)} problems', file=sys.stderr)


if __name__ == '__main__':
    main()
