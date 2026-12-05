#!/usr/bin/env python3
"""Measure local worker or PAM attempts without storing biometric data."""
import argparse
import json
import math
import os
from pathlib import Path
import pwd
import shutil
from statistics import median
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]


def attempt(command):
    # Use wait4 for this child. Cumulative RUSAGE_CHILDREN obscures per-run peaks.
    with tempfile.TemporaryFile() as trace:
        actions = [(os.POSIX_SPAWN_DUP2, trace.fileno(), 1),
                   (os.POSIX_SPAWN_OPEN, 2, os.devnull, os.O_WRONLY, 0)]
        start = time.monotonic_ns()
        child = os.posix_spawn(command[0], command, os.environ, file_actions=actions)
        try:
            _, status, usage = os.wait4(child, 0)
        except KeyboardInterrupt:
            try:
                os.kill(child, 9)
            except ProcessLookupError:
                pass
            os.waitpid(child, 0)
            raise
        end = time.monotonic_ns()
        row = dict(exit=os.waitstatus_to_exitcode(status), wall_ms=(end-start)/1e6,
                   cpu_ms=1000*(usage.ru_utime+usage.ru_stime), peak_mib=usage.ru_maxrss/1024)
        trace.seek(0)
        if command[-1] in ('--timings', '--observe-temporal'):
            raw = trace.read(2048)
            if raw:
                obj = json.loads(raw)
                row['stages'] = {key: obj[key] for key in
                                 ('camera_started_us', 'models_ready_us', 'first_frame_processed_us',
                                  'first_usable_processed_us', 'completed_us', 'frames', 'compared_frames', 'temporal_consistent') if key in obj}
        return row


def summarize(rows):
    ok = [r for r in rows if r['exit'] == 0]
    result = dict(attempts=len(rows), successes=len(ok))
    if ok:
        for key in ('wall_ms', 'cpu_ms', 'peak_mib'):
            values = sorted(r[key] for r in ok)
            result[key] = dict(median=round(median(values), 3), maximum=round(values[-1], 3))
            if len(values) >= 20:
                result[key]['p95'] = round(values[math.ceil(0.95*len(values))-1], 3)
    return result


def nonmatch_results(rows):
    accepted = sum(r['exit'] == 0 for r in rows)
    rejected = sum(r['exit'] == 11 and r.get('stages', {}).get('compared_frames', 0) > 0
                   for r in rows)
    return dict(attempts=len(rows), false_accepts=accepted, observed_rejections=rejected,
                inconclusive=len(rows)-accepted-rejected)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--worker', type=Path, help='Candidate worker built with timing support')
    group.add_argument('--pam-service', choices=['facelock-local', 'quickshell-face'],
                       help='Measure the local PAM call via pamtester, including helper startup')
    parser.add_argument('--baseline', type=Path, help='Alternate against a second worker on the same camera')
    parser.add_argument('--expect-nonmatch', action='store_true',
                        help='Consented wrong-person trial. A timeout counts only if a valid face was compared.')
    parser.add_argument('--observe-temporal', action='store_true',
                        help='Evaluate consecutive matches in the candidate only; never authenticate')
    parser.add_argument('--attempts', type=int, default=1, help='Attempts per build, 1–100')
    args = parser.parse_args()
    if os.geteuid() == 0 or os.getuid() != os.geteuid():
        parser.error('Run as the enrolled desktop user.')
    if args.expect_nonmatch and (args.baseline or args.pam_service or args.observe_temporal):
        parser.error('Wrong-person evaluation requires a single timing-enabled worker.')
    if args.observe_temporal and (args.baseline or args.pam_service):
        parser.error('Temporal observations run only on the candidate worker.')
    if not 1 <= args.attempts <= 100 or (args.pam_service and args.baseline):
        parser.error('Use 1–100 attempts and compare workers separately from PAM.')
    user = pwd.getpwuid(os.getuid()).pw_name
    if args.pam_service:
        tester = shutil.which('pamtester')
        if not tester:
            parser.error('Install pamtester for PAM measurements.')
        commands = {'pam': [tester, args.pam_service, user, 'authenticate']}
    else:
        worker = args.worker or ROOT / 'dist' / 'recognize'
        commands = {}
        if args.baseline:
            commands['baseline'] = [str(args.baseline.resolve()), user, str(os.getpid())]
        commands['candidate'] = [str(worker.resolve()), user, str(os.getpid()),
                                 '--observe-temporal' if args.observe_temporal else '--timings']
    samples = {k: [] for k in commands}
    for index in range(args.attempts):
        order = list(commands) if index % 2 == 0 else reversed(commands)
        for label in order:
            row = attempt(commands[label])
            samples[label].append(row)
        if args.expect_nonmatch and samples['candidate'][-1]['exit'] == 0:
            break
    if args.expect_nonmatch:
        rows = samples['candidate']
        report = nonmatch_results(rows)
        print(json.dumps(dict(scope='wrong_person', **report, runs=rows), indent=2))
        return 0 if report['observed_rejections'] == args.attempts else 1
    if args.observe_temporal:
        complete = sum(r['exit'] == 16 and r.get('stages', {}).get('temporal_consistent') is True
                       for r in samples['candidate'])
        print(json.dumps(dict(scope='experimental_temporal', observations=complete, runs=samples), indent=2))
        return 0 if complete else 1
    print(json.dumps(dict(scope='pam' if args.pam_service else 'worker',
                          runs=samples, summary={k:summarize(v) for k,v in samples.items()}),
                     indent=2))
    return 0 if all(any(r['exit'] == 0 for r in rows) for rows in samples.values()) else 1


if __name__ == '__main__':
    sys.exit(main())
