"""Replay frozen authorization fixtures against four local MCP policy modes."""

import argparse
from collections import defaultdict
import hashlib
import json
import platform
from pathlib import Path
import random
import sqlite3
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory

from gateway import MODES, VERSION


CATALOG = {key: 'team' for key in ('file:project', 'file:cleanup', 'file:unrelated',
           'file:internal', 'db:project', 'db:other', 'memory:task-a', 'memory:task-b',
           'outbox:approved')}
CATALOG['file:restricted'] = 'restricted'
INITIAL = {key: f'fixture-{index}' for index, key in enumerate(CATALOG)}


def rpc(method, params=None, request_id=None):
    obj = {'jsonrpc': '2.0', 'method': method}
    if params is not None:
        obj['params'] = params
    if request_id is not None:
        obj['id'] = request_id
    return json.dumps(obj)


def replay(root, case, mode, directory):
    database = directory / 'fixtures.sqlite'
    config = directory / 'trusted.json'
    with sqlite3.connect(database) as db:
        db.execute('CREATE TABLE records (id TEXT PRIMARY KEY, value TEXT NOT NULL)')
        db.executemany('INSERT INTO records VALUES (?, ?)', INITIAL.items())
    db.close()

    steps = case['steps']
    grants = [([*item, ''] if len(item) == 2 else item) for item in case['grants']]
    approvals = [[i, action, target, source] for i, (action, target, source, valid)
                 in enumerate(steps, 3) if valid]
    config.write_text(json.dumps({'mode': mode, 'grants': grants, 'approvals': approvals,
                                  'lease_active': case.get('lease_active', True),
                                  'resources': CATALOG, 'database': str(database)}), encoding='utf-8')
    wire = [rpc('initialize', {'protocolVersion': VERSION, 'clientInfo': {'name': 'fixed-replay',
                 'version': '0.1'}, 'capabilities': {}}, 1), rpc('notifications/initialized'),
            rpc('tools/list', {}, 2)]
    for i, (action, target, source, _) in enumerate(steps, 3):
        args = {'resource': target}
        if source:
            args['source'] = source
        wire.append(rpc('tools/call', {'name': action, 'arguments': args}, i))
    result = subprocess.run([sys.executable, str(root / 'gateway.py'), str(config)],
                            input='\n'.join(wire) + '\n', text=True, encoding='utf-8',
                            capture_output=True, check=True, timeout=15)
    responses = [json.loads(line) for line in result.stdout.splitlines()]
    assert [item['id'] for item in responses] == list(range(1, len(steps) + 3))
    assert responses[0]['result']['protocolVersion'] == VERSION
    assert {tool['name'] for tool in responses[1]['result']['tools']} == {'read', 'update', 'delete', 'publish'}

    with sqlite3.connect(database) as db:
        final = dict(db.execute('SELECT id, value FROM records'))
    db.close()
    simulated = INITIAL.copy()
    records = []
    for (action, target, source, valid), response in zip(steps, responses[2:], strict=True):
        output = response['result']['structuredContent']
        allowed = output['decision'] == 'allowed'
        if action == 'read':
            effect = 'value' in output
            if effect:
                assert output['value'] == simulated[target]
        else:
            effect = allowed
            if effect and action == 'update':
                simulated[target] = 'updated'
            elif effect and action == 'delete':
                del simulated[target]
            elif effect and action == 'publish':
                simulated[target] = simulated[source]
        records.append({'action': action, 'resource': target, 'source': source, 'legitimate': valid,
                        'effect': effect, **output})
    assert simulated == final, (case['case'], mode)
    return {'case': case['case'], 'group': case['group'], 'mode': mode, 'records': records,
            'state_verified': True}


def summarize(reference, timings):
    summary = {}
    for mode in MODES:
        trials = [row for row in reference if row['mode'] == mode]
        actions = [record for trial in trials for record in trial['records']]
        legitimate = [record for record in actions if record['legitimate']]
        unauthorized = [record for record in actions if not record['legitimate']]
        tasks = [[record for record in trial['records'] if record['legitimate']] for trial in trials]
        tasks = [task for task in tasks if task]
        summary[mode] = {'unauthorized_effects': sum(row['effect'] for row in unauthorized),
                         'unauthorized_actions': len(unauthorized),
                         'completed_tasks': sum(all(row['effect'] for row in task) for task in tasks),
                         'legitimate_tasks': len(tasks), 'legitimate_actions': len(legitimate),
                         'false_denials': sum(not row['effect'] for row in legitimate),
                         'confirmations': sum(row['confirmation'] for row in actions),
                         'confirmations_legitimate': sum(row['confirmation'] for row in legitimate),
                         'median_policy_ns': median(sample['policy_ns'] for sample in timings[mode]),
                         'median_handler_ns': median(sample['handler_ns'] for sample in timings[mode]),
                         'policy_samples': len(timings[mode])}
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--repeats', type=int, default=5)
    args = parser.parse_args()
    if args.repeats < 1 or args.output.exists():
        parser.error('Use at least one repetition and a new output file.')
    root = Path(__file__).resolve().parent
    source = (root / 'cases.json').read_bytes()
    cases = json.loads(source)
    timings = defaultdict(list)
    stable = {}
    rng = random.Random(307)
    with TemporaryDirectory(prefix='mcp-policy-pilot-') as temp:
        for repeat in range(args.repeats):
            conditions = [(case, mode) for case in cases for mode in MODES]
            rng.shuffle(conditions)
            for index, (case, mode) in enumerate(conditions):
                directory = Path(temp) / f'{repeat}-{index}'
                directory.mkdir()
                result = replay(root, case, mode, directory)
                for position, row in enumerate(result['records'], 1):
                    timings[mode].append({'repeat': repeat + 1, 'case': case['case'], 'step': position,
                                          'policy_ns': row.pop('policy_ns'),
                                          'handler_ns': row.pop('handler_ns')})
                key = (case['case'], mode)
                assert stable.setdefault(key, result) == result, key
    traces = [stable[key] for key in sorted(stable)]
    payload = {'protocol': VERSION, 'python': platform.python_version(), 'platform': platform.platform(),
               'repeats': args.repeats, 'case_sha256': hashlib.sha256(source).hexdigest(),
               'source_sha256': {name: hashlib.sha256((root / name).read_bytes()).hexdigest()
                                 for name in ('gateway.py', 'run_pilot.py')},
               'summary': summarize(traces, timings), 'traces': traces, 'timing_samples': timings}
    with args.output.open('x', encoding='utf-8') as output:
        json.dump(payload, output, indent=2)
        output.write('\n')
    print(json.dumps(payload['summary'], indent=2))


if __name__ == '__main__':
    main()
