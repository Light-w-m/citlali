"""Measure delivered frames and long stalls in each actual EXE animation."""

import argparse
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def percentile(values, fraction):
    return sorted(values)[round((len(values) - 1) * fraction)] if values else 0


def summarize(raw):
    report = {}
    for name in dict.fromkeys(row[0] for row in raw['draws']):
        segments = []
        previous = None
        for row in raw['draws']:
            if row[0] == name:
                if previous != name:
                    segments.append([])
                if not segments[-1] or segments[-1][-1][1] != row[1]:
                    segments[-1].append(row)
            previous = row[0]
        gaps = [(b[2] - a[2]) * 1000 for segment in segments for a, b in zip(segment, segment[1:])]
        render = [ms for row, ms in zip(raw['draws'], raw['render_ms']) if row[0] == name]
        elapsed = sum(segment[-1][2] - segment[0][2] for segment in segments if len(segment) > 1)
        intervals = sum(max(0, len(segment) - 1) for segment in segments)
        report[name] = {
            'drawn_frames': sum(map(len, segments)),
            'fps': round(intervals / elapsed, 3) if elapsed else 0,
            'p95_gap_ms': round(percentile(gaps, 0.95), 3),
            'p99_gap_ms': round(percentile(gaps, 0.99), 3),
            'max_gap_ms': round(max(gaps, default=0), 3),
            'gaps_over_34ms': sum(ms > 34 for ms in gaps),
            'gaps_over_50ms': sum(ms > 50 for ms in gaps),
            'p99_render_ms': round(percentile(render, 0.99), 3),
            'max_render_ms': round(max(render, default=0), 3),
        }
    return report


def transitions(raw):
    """Count the exact frame interval across a change in the drawn action."""
    draws = raw['draws']
    return [
        {'from': left[0], 'to': right[0], 'gap_ms': round(1000 * (right[2] - left[2]), 3)}
        for left, right in zip(draws, draws[1:])
        if left[0] != right[0]
    ]


def measure(exe, output, cases):
    output.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env['TEMP'] = env['TMP'] = r'D:\AI\DeepSeek\tmp'
    reports, switches = {}, {}
    specs = {
        'main': (54, [], 'playback-qa.json'),
        'drag': (9, ['--qa-drag'], 'drag-playback-qa.json'),
        'stomp': (8, ['--qa-stomp'], 'stomp-playback-qa.json'),
        'walk': (10, ['--qa-walk'], 'walk-playback-qa.json'),
    }
    for name in cases:
        seconds, flags, filename = specs[name]
        subprocess.run(
            [str(exe), '--qa-passive', '--qa-seconds', str(seconds), '--qa-scale', '1.3', *flags],
            cwd=exe.parent,
            env=env,
            check=True,
            timeout=seconds + 30,
        )
        path = exe.parent / 'work' / filename
        raw = json.loads(path.read_text(encoding='utf-8'))
        (output / filename).write_text(json.dumps(raw), encoding='utf-8')
        reports[name] = summarize(raw)
        switches[name] = transitions(raw)
        print(json.dumps({name: reports[name]}), flush=True)
    (output / 'transitions.json').write_text(
        json.dumps(switches, indent=2) + '\n', encoding='utf-8'
    )
    (output / 'summary.json').write_text(json.dumps(reports, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--exe', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument(
        '--cases',
        nargs='+',
        choices=['main', 'drag', 'stomp', 'walk'],
        default=['main', 'drag', 'stomp', 'walk'],
    )
    args = parser.parse_args()
    measure(args.exe.resolve(), args.output.resolve(), args.cases)
