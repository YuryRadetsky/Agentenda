"""Offline paired-task report. Input times include review and corrections."""
import csv
import json
import math
import re
import sys
from collections import Counter, defaultdict
from statistics import median

HEADER = 'participant,pair,baseline_min,agentenda_min,accepted,friction'.split(',')


def report(stream):
    rows = csv.DictReader(stream)
    if rows.fieldnames != HEADER:
        raise ValueError('Use docs/pilot.csv headers')
    savings, seen, friction = defaultdict(list), set(), Counter()
    minutes = passed = 0
    for row in rows:
        key = row['participant'], row['pair']
        if (None in row or not all(re.fullmatch(r'[A-Za-z0-9_-]{1,24}', v or '') for v in key)
                or key in seen or row['accepted'] not in ('0','1')
                or row['friction'] not in ('none','setup','routing','approval','monitor','quality','other')):
            raise ValueError(f'Check codes or duplicate on line {rows.line_num}')
        base, tool = float(row['baseline_min']), float(row['agentenda_min'])
        if not all(math.isfinite(t) and t > 0 for t in (base, tool)):
            raise ValueError(f'Invalid minutes on line {rows.line_num}')
        seen.add(key)
        if row['friction'] != 'none':
            friction[row['friction']] += 1
        if row['accepted'] == '1':
            passed += 1
            minutes += base - tool
            savings[key[0]].append(100 * (1 - tool/base))
    return dict(participants=len({p for p,_ in seen}), pairs=len(seen), accepted=passed,
                failed=len(seen)-passed, participants_with_accepted_pairs=len(savings),
                minutes_saved_accepted=round(minutes,2) if passed else None,
                median_developer_saving_pct=round(median(map(median,savings.values())),2) if savings else None,
                friction=dict(friction))


if __name__ == '__main__':
    with open(sys.argv[1], encoding='utf-8-sig', newline='') as source:
        print(json.dumps(report(source), indent=2))
