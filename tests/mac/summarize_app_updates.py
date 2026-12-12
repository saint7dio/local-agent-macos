"""Summarize a PID's top-level Instruments app-update phase, never FPS.

Export hitches-updates with xctrace first. Presentation and GPU work are excluded.
"""
import argparse
import json
import math
import xml.etree.ElementTree as ET
from collections import defaultdict
from pathlib import Path


def summarize(xml, pid, start_ns, end_ns, budget_ns=16_700_000):
    root = ET.fromstring(xml)
    ids = {el.attrib['id']: el for el in root.iter() if 'id' in el.attrib}

    def resolve(el):
        seen = set()
        while el is not None and 'ref' in el.attrib:
            key = el.attrib['ref']
            if key in seen or key not in ids:
                raise ValueError('Invalid or cyclic Instruments reference')
            seen.add(key)
            el = ids[key]
        return el

    def value(el):
        el = resolve(el)
        return None if el is None else el.text

    spans = defaultdict(list)
    tables = 0
    for node in root.iter('node'):
        schema = node.find('schema')
        if schema is None or schema.get('name') != 'hitches-updates':
            continue
        tables += 1
        columns = [col.findtext('mnemonic') for col in schema.findall('col')]
        for row in node.findall('row'):
            if len(row) != len(columns):
                raise ValueError('Unexpected Instruments row shape')
            fields = dict(zip(columns, row))
            process = resolve(fields.get('process'))
            if process is None or int(value(process.find('pid')) or -1) != pid:
                continue
            start = int(value(fields['start']))
            if not start_ns <= start < end_ns:
                continue
            if int(value(fields['containment-level'])) != 0:
                continue
            duration = int(value(fields['duration']))
            if duration < 0:
                raise ValueError('Negative duration')
            key = (value(fields['display']), int(value(fields['swap-id'])),
                   int(value(fields['surface-id'])))
            spans[key].append((start, start + duration))
    if tables != 1:
        raise ValueError('Expected exactly one hitches-updates table')
    durations = []
    for intervals in spans.values():
        merged = []
        for a, b in sorted(set(intervals)):
            if merged and a <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
            else:
                merged.append((a, b))
        durations.append(sum(b - a for a, b in merged))
    count = len(durations)
    within = sum(d <= budget_ns for d in durations)
    return dict(metric='App-update CPU phase; NOT FPS or presentation latency',
                pid=pid, window_ns=[start_ns, end_ns], unique_frame_keys=count,
                budget_ms=budget_ns / 1e6, within_budget=within,
                within_budget_percent=100 * within / count if count else None,
                p95_update_ms=sorted(durations)[math.ceil(.95 * count) - 1] / 1e6 if count else None,
                max_update_ms=max(durations) / 1e6 if count else None,
                whole_frame_acceptance=False)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('xml', type=Path)
    parser.add_argument('--pid', type=int, required=True)
    parser.add_argument('--start-ms', type=float, required=True)
    parser.add_argument('--end-ms', type=float, required=True)
    args = parser.parse_args()
    if args.pid <= 0 or not 0 <= args.start_ms < args.end_ms:
        parser.error('Positive PID and ordered nonnegative window required')
    print(json.dumps(summarize(args.xml.read_text(), args.pid,
                              round(args.start_ms * 1e6), round(args.end_ms * 1e6)), indent=2))
