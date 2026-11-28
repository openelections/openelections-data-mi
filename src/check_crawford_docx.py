#!/usr/bin/env python3
"""Cross-check src/crawford_general_2026.py output against the countywide
'Official Total Results.docx' (single 7k-char countywide report flattened
into table text runs).  Docx contest rhythm is the per-precinct PDF's:
title '(Vote for N) ... CandidatePartyTotal <rows> Total Votes <unres>'.
Rows are 'NAME CODEn' (partisan) or 'NAME n' nonpartisan / proposals.
"""
import collections
import csv
import re
import sys
import zipfile
import xml.etree.ElementTree as ET

W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
VT = re.compile(r'\(Vote for\s+(\d+)\)')
TV = re.compile(r'Total Votes([\d,]+)')
CPT = re.compile(r'CandidatePartyTotal')
ROW = re.compile(r'([A-Z][^0-9]*?) ?((?:DEM|REP|LIB|UST|GRN|NPA|WC|NL) )?'
                 r'(\d[\d,]*)')
UNRES = re.compile(r'Unresolved Write-In(\d[\d,]*)')

REN = {'Straight Party Ticket': 'Straight Party',
       'Governor and Lieutenant Governor': 'Governor',
       'United States Senator': 'U.S. Senate',
       'Member of the State Board of Education': 'State Board of Education'}
DISTRICT = re.compile(r'^(Representative in Congress|State Senator|'
                      r'Representative in State Legislature) '
                      r'(\d+)(?:st|nd|rd|th) District$')


def map_title(t):
    m = DISTRICT.match(t)
    if m:
        return {'Representative in Congress': 'U.S. House',
                'State Senator': 'State Senate',
                'Representative in State Legislature': 'State House'}[
            m.group(1)], m.group(2)
    name = REN.get(t, t)
    return name, ''


def docx_entries():
    z = zipfile.ZipFile('/Users/dwillis/code/openelections-sources-mi/2026/'
                        'general/Crawford County Nov 2026 General Official '
                        'Total Results.docx')
    root = ET.fromstring(z.read('word/document.xml'))
    text = ''.join(t.text or '' for t in root.iter(W + 't'))
    out = []
    for tm in VT.finditer(text):
        tv = TV.search(text, tm.end())
        if tv is None:
            tv = type(tv)  # unreachable; guard
        pre = text[tm.end():tv.start()]
        m_cpt = CPT.search(pre)
        body = pre[m_cpt.end():] if m_cpt else pre
        entries = []
        for rm in ROW.finditer(body):
            name = ' '.join(rm.group(1).split())
            name = re.sub(r' (DEM|REP|LIB|UST|GRN|NPA|WC|NL)$', '', name)
            entries.append([name, int(rm.group(3).replace(',', ''))])
        m_unres = list(UNRES.finditer(text, 0, tm.start()))
        if m_unres:
            title = text[m_unres[-1].end():tm.start()]
        else:
            title = text[:tm.start()]
        # drop the report header from the first title
        title = re.sub(r'^.*?(?=Straight Party)', '', title, flags=re.S)
        out.append([' '.join(title.split()), entries,
                    int(tv.group(1).replace(',', ''))])
    return out


def main():
    csv_path = sys.argv[1] if len(sys.argv) > 1 else '/tmp/crawford_2026.csv'
    contests = docx_entries()

    rows = [r for r in list(csv.reader(open(csv_path)))[1:]
            if r[2] != 'Ballots Cast']
    cand = collections.defaultdict(lambda: collections.defaultdict(int))
    totals = collections.defaultdict(int)
    for r in rows:
        if r[5] == 'Write-In':
            continue
        cand[(r[2], r[3])][r[5]] += int(r[6])
        totals[(r[2], r[3])] += int(r[6])

    # docx extraction order: title k is followed by contest k's body; the
    # extracted title itself is the text *preceding* the '(Vote for', i.e.
    # contest k's title
    bad = 0
    for k, (title, entries, tvv) in enumerate(contests):
        office, district = map_title(title)
        csv_tv = totals.get((office, district), 0)
        if csv_tv != tvv:
            print(f'TV DIFF: {office}: docx {tvv} vs csv {csv_tv}')
        for name, votes in entries:
            key = ' '.join(name.split())
            cv = cand.get((office, district), {}).get(key)
            if cv is None:
                print(f'  MISSING: {office} / {key} docx {votes}')
                bad += 1
            elif cv != votes:
                print(f'  DIFF: {office} / {key}: docx {votes} csv {cv}')
                bad += 1
    print(f'{bad} diffs across {len(contests)} docx contests')


if __name__ == '__main__':
    main()
