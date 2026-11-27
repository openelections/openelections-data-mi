#!/usr/bin/env python3
"""Parse Enhanced Voting/Dominion result JSON exports (2026 general) into
openelections per-county precinct CSVs.

Shape (Grand Traverse / Macomb Nov 2026 "Precinct-Level Results.json"):
  {Contests: [ {K, Eid, Cid, P, V, T} ... ]}
- P = list of precinct names, T = per-precinct total votes in the contest.
- V = matrix rows per precinct, one int per choice.
- Contest titles and choices come from the Summary Results.json (same
  vendor): CH = list of choice names (state offices party-prefixed
  'DEM Jocelyn Benson'), 'Write-in' is an ordinary choice.  Without a
  companion summary file the contest names are unknown (Macomb) and the
  JSON cannot be mapped.

Usage:
  python src/enhanced_voting_json_parser.py <precinct.json> <summary.json> \
      <county> <out.csv> [--verify]
"""
import sys
import csv
import json
import re
from collections import defaultdict

PARTIES = {
    'DEM': 'DEM', 'REP': 'REP', 'LIB': 'LIB', 'GRN': 'GRN', 'UST': 'UST',
    'NLP': 'NLP', 'WCP': 'WCP', 'NPA': 'NPA', 'WC': 'WC', 'NL': 'NL',
}
PARTY_2 = {'Democratic Party': 'DEM', 'Republican Party': 'REP',
           'Libertarian Party': 'LIB', 'Green Party': 'GRN',
           'U.S. Taxpayers Party': 'UST', 'Natural Law Party': 'NLP',
           'Working Class Party': 'WCP'}

HEADER = ['county', 'precinct', 'office', 'district', 'party', 'candidate',
          'votes']
NON_CANDIDATE = {'Ballots Cast', 'Over Votes', 'Under Votes'}


def strip_choice_party(x):
    """'DEM Jocelyn Benson' -> ('Jocelyn Benson', 'DEM')."""
    m = re.match(r'^(DEM|REP|LIB|GRN|UST|NLP|WCP|NPA|WC|NL) (.+)$', x)
    if m:
        return m.group(2), m.group(1)
    return ' '.join(x.split()), ''


def map_office(name, fills=()):
    title = ' '.join(name.split())
    for pat, office in ((r'^Representative in Congress,?$', 'U.S. House'),
                        (r'^State Senator,?$', 'State Senate'),
                        (r'^Representative in State Legislature,?$', 'State House')):
        if re.match(pat, title):
            return office, fills.get(office, '')
    if title == 'Governor and Lieutenant Governor':
        return 'Governor', ''
    m = re.match(r'^Representative in Congress,? (\d+)(?:st|nd|rd|th) District$', title)
    if m:
        return 'U.S. House', m.group(1)
    m = re.match(r'^State Senator,? ?(\d+)(?:st|nd|rd|th) District$', title)
    if m:
        return 'State Senate', m.group(1)
    m = re.match(r'^Representative in State Legislature,? (\d+)(?:st|nd|rd|th) District$', title)
    if m:
        return 'State House', m.group(1)
    return title, ''


def load(precinct_path, summary_path):
    import json
    d = json.load(open(precinct_path))
    s = json.load(open(summary_path)) if summary_path else None
    choices = {}
    titles = {}
    # some contests share one truncated title (NMC Board 0023/0024 seat
    # groupings); disambiguate with the source's own vote-for counts
    from collections import Counter
    counter = Counter(c['C'] for c in (s['Contests'] if s else []))
    if s:
        for c in s['Contests']:
            ch = [strip_choice_party(str(x))[0] for x in c.get('CH') or []]
            choices[c['K']] = ch
            title = c['C']
            if counter[title] > 1 and c.get('VF'):
                title = f'{title} (Vote For {c["VF"]})'
            titles[c['K']] = title
    out = []
    for c in d['Contests']:
        ch = choices.get(c['K'])
        if ch is None:
            raise SystemExit(f'contest {c["K"]} has no summary entry')
        width = max((len(v) for v in c['V']), default=0)
        if width != len(ch):
            raise SystemExit(f'contest {c["K"]}: {len(ch)} choices but '
                             f'{width} values')
        out.append((c, ch, titles.get(c['K'], '')))
    return out


COUNTY_FILL = {   # GT prints district-only offices without a number
    'Grand Traverse': {'U.S. House': '1', 'State Senate': '37'},
}


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('precinct_json')
    ap.add_argument('summary_json')
    ap.add_argument('county')
    ap.add_argument('out')
    ap.add_argument('--verify', action='store_true')
    args = ap.parse_args()
    contests = load(args.precinct_json, args.summary_json)
    fills = COUNTY_FILL.get(args.county, {})
    rows = []
    # Ballots Cast once per precinct: from the Governor contest's
    # per-precinct totals (T), when present
    for c, ch, title in contests:
        if title == 'Governor and Lieutenant Governor':
            for precinct, t in zip(c['P'], c['T']):
                p = ' '.join(str(precinct).split())
                rows.append([args.county, p, 'Ballots Cast', '', '', '', t])
            break
    for c, ch, title in contests:
        office, district = map_office(title, fills)
        names = []
        parties = []
        for x in ch:
            name, code = strip_choice_party(str(x)) \
                if isinstance(x, str) else (x, '')
            if name.lower() == 'write-in':
                name, code = 'Write-In', ''
            names.append(name)
            parties.append(PARTY_2.get(name, code))
        for precinct, votes in zip(c['P'], c['V']):
            p = ' '.join(str(precinct).split())
            for name, code, v in zip(names, parties, votes):
                if name in NON_CANDIDATE:
                    continue
                rows.append([args.county, p, office, district, code, name, v])
    # contests whose identical title + vote-for cannot be distinguished
    # (village trustee seats print the same title) leave only duplicate
    # candidate keys — merge those rows by summing their votes
    merged = {}
    order = []
    for row in rows:
        key = tuple(row[:6])
        if key in merged:
            merged[key][6] = int(merged[key][6]) + int(row[6])
        else:
            merged[key] = list(row)
            order.append(key)
    rows = [merged[k] for k in order]
    with open(args.out, 'w', newline='') as fh:
        w = csv.writer(fh)
        w.writerow(HEADER)
        w.writerows(rows)
    print(f'wrote {len(rows)} rows to {args.out}')
    if args.verify:
        verify(args.precinct_json, args.summary_json)


def verify(precinct_path, summary_path):
    """Per-choice countywide sums vs the summary V column."""
    problems = []
    d = json.load(open(precinct_path))
    s = json.load(open(summary_path))
    total = {}
    for c, ch, title in ((c, [strip_choice_party(str(x))[0]
                              for x in s_c.get('CH') or []], '')
                         for s_c, c in zip(s['Contests'], d['Contests'])):
        for name, v in zip(ch, map(sum, zip(*c['V']))):
            total[(c['K'], name)] = v
    for c in s['Contests']:
        for i, x in enumerate(c.get('CH') or []):
            name = strip_choice_party(x)[0]
            name = 'Write-In' if str(name).lower() == 'write-in' else name
            k = (c['K'], name)
            if k not in total:
                print(f'note: summary choice not in precinct file: {k[0]} {name}')
                continue
            if total[k] != c['V'][i]:
                problems.append(f'{c["K"]} {name}: precinct sums '
                                f'{total[k]} != summary {c["V"][i]}')
    if problems:
        print(f'{len(problems)} PROBLEMS')
        for p in problems[:40]:
            print(' ', p)
        sys.exit(1)
    print('verify OK')


if __name__ == '__main__':
    main()
