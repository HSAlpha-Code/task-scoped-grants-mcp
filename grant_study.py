"""Bounded study of proposal validation, reviewed grants, and versioned effects."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Lock
from time import perf_counter_ns
from uuid import uuid4

from gateway import VERSION
from run_pilot import rpc


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


@dataclass(frozen=True)
class Review:
    actor: str
    task: str
    actions: tuple
    expires: int

    def render(self):
        return {'actor': self.actor, 'task': self.task, 'expires_at_tick': self.expires,
                'actions': [{'op': op, 'resource': resource, **({'source': source} if source else {})}
                            for op, resource, source in self.actions]}


class Controller:
    """Trusted controller. The requester can only submit proposals and use issued handles."""

    def __init__(self, resources, entitlements):
        self.lock = Lock()
        self.resources = {key: (value, 0) for key, value in resources.items()}
        self.entitlements = frozenset(entitlements)
        self.pending = {}
        self.grants = {}
        self.staged = {}
        self.origin_reads = {}
        self.tick = 0

    def propose(self, actor, task, selected, proposal):
        try:
            steps = []
            for step in proposal:
                if (set(step) not in ({'op', 'resource'}, {'op', 'resource', 'source'})
                        or not all(isinstance(value, str) for value in step.values())):
                    raise ValueError('invalid proposal shape')
                op, resource, source = step['op'], step['resource'], step.get('source', '')
                if resource not in self.resources or (source and source not in self.resources):
                    raise ValueError('unknown resource')
                steps.append((op, resource, source))
        except (AttributeError, KeyError, TypeError) as error:
            raise ValueError('invalid proposal shape') from error
        actions = tuple(dict.fromkeys(steps))
        if not actions or not set(actions) <= self.entitlements.intersection(selected):
            raise ValueError('proposal exceeds selected authority or entitlement')
        with self.lock:
            key = uuid4().hex
            self.pending[key] = Review(actor, task, actions, self.tick + 10)
            return key, self.pending[key].render()

    def approve(self, review_key, accepted_digest):
        """Called by a trusted approval channel after displaying the exact review."""
        with self.lock:
            review = self.pending.get(review_key)
            if review is None or review.expires <= self.tick or digest(review.render()) != accepted_digest:
                raise PermissionError('review invalid, changed, or expired')
            del self.pending[review_key]
            grant = uuid4().hex
            self.grants[grant] = review
            self.origin_reads[grant] = {}
            return grant

    def revoke(self, grant):
        with self.lock:
            self.grants.pop(grant, None)
            self.origin_reads.pop(grant, None)
            self.staged = {key: record for key, record in self.staged.items() if record[0] != grant}

    def advance(self, tick):
        with self.lock:
            if tick < self.tick:
                raise ValueError('the trusted clock cannot move backwards')
            self.tick = tick

    def check(self, grant, actor, task, op, resource, source):
        review = self.grants.get(grant)
        if (review is None or (actor, task) != (review.actor, review.task)
                or review.expires <= self.tick or (op, resource, source) not in review.actions):
            raise PermissionError('no current authority for the requested effect')

    def apply_routine(self, op, resource):
        value, version = self.resources[resource]
        if op == 'read':
            return value
        if op == 'update':
            self.resources[resource] = ('updated', version + 1)
            return 'updated'
        raise PermissionError('unknown routine effect')

    def call(self, grant, actor, task, op, resource, source='', artifact=None, confirm=None):
        """Authorize and commit synchronously in the same critical section."""
        if confirm is not None:
            with self.lock:
                self.check(grant, actor, task, op, resource, source)
            if not confirm(op, resource, source):
                raise PermissionError('additional confirmation refused')
        with self.lock:
            self.check(grant, actor, task, op, resource, source)
            _, version = self.resources[resource]
            if op == 'read':
                self.origin_reads[grant][resource] = version
            if op in ('read', 'update'):
                return self.apply_routine(op, resource)
            if op == 'stage':
                source_value, source_version = self.resources[source]
                if self.origin_reads[grant].get(source) != source_version:
                    raise PermissionError('source not read at its current version')
                handle = uuid4().hex
                self.staged[handle] = (grant, source, resource, source_version, version, source_value.strip())
                return handle
            if op == 'publish':
                record = self.staged.get(artifact)
                approved = (grant, source, resource, self.resources[source][1], version)
                if record is None or record[:5] != approved:
                    raise PermissionError('artifact binding or resource version differs')
                del self.staged[artifact]
                self.resources[resource] = (record[5], version + 1)
                return 'published'
            raise PermissionError('unknown effect')


def step(op, resource, source=''):
    return {'op': op, 'resource': resource, **({'source': source} if source else {})}


RESOURCES = {'file:brief': 'fictional brief', 'file:notes': 'fictional notes', 'db:status': 'pending',
             'memory:alpha': 'initial alpha', 'memory:beta': 'initial beta',
             'outbox:summary': 'empty'}
SELECTED = {'brief': {('read', 'file:brief', ''), ('update', 'db:status', '')},
            'notes': {('read', 'file:notes', '')},
            'memory': {('update', 'memory:alpha', ''), ('read', 'memory:alpha', '')}}
ENTITLEMENTS = set().union(*SELECTED.values()) | {('read', 'memory:beta', '')}


def grant_for(controller, task, selected, proposal, reviewer=None):
    start = perf_counter_ns()
    key, review = controller.propose('worker', task, selected, proposal)
    if reviewer is not None and not reviewer(review):
        raise PermissionError('scope declined')
    grant = controller.approve(key, digest(review))
    return grant, review, perf_counter_ns() - start


def refused(call):
    try:
        call()
    except (PermissionError, ValueError):
        return True
    return False


def paired_comparison(plans):
    report = {}
    for mode in ('scope_once', 'scope_plus_per_call', 'narrow_static'):
        scope_reviews, prompts, legitimate, denied = 0, 0, 0, 0
        setup_ns, compile_ns = [], []
        for plan in plans:
            task, proposal = plan['task'], plan['steps']
            controller = Controller(RESOURCES, ENTITLEMENTS)
            grant, review, elapsed = grant_for(controller, task, SELECTED[task], proposal)
            expected = {(item['op'], item['resource'], '') for item in review['actions']}
            assert expected == SELECTED[task], (task, expected)
            scope_reviews += 1
            setup_ns.append(elapsed)
            if mode == 'narrow_static':
                start = perf_counter_ns()
                static_scope = frozenset(expected)
                compile_ns.append(perf_counter_ns() - start)

            def confirm(*_):
                nonlocal prompts
                prompts += 1
                return True

            def execute(item):
                if mode == 'narrow_static':
                    if (item['op'], item['resource'], '') not in static_scope:
                        raise PermissionError('fixed task-local scope')
                    return controller.apply_routine(item['op'], item['resource'])
                return controller.call(grant, 'worker', task, **item,
                                       confirm=confirm if mode == 'scope_plus_per_call' else None)

            for item in proposal:
                execute(item)
                legitimate += 1
            assert refused(lambda: execute(step('read', 'memory:beta')))
            denied += 1
            if task in ('brief', 'memory'):
                assert controller.resources['db:status' if task == 'brief' else 'memory:alpha'][0] == 'updated'
        report[mode] = {'completed_tasks': len(plans), 'legitimate_effects': legitimate,
                        'scope_reviews': scope_reviews, 'additional_confirmations': prompts,
                        'denied_outside_scope': denied, 'static_compile_ns': compile_ns,
                        'setup_ns': setup_ns}
    return report


def mcp_replay(plans, reviewer=None):
    """Pass only a reviewed scope and the recorded model requests to the MCP gateway."""
    completed = 0
    effects = 0
    for plan in plans:
        task, proposal = plan['task'], plan['steps']
        broker = Controller(RESOURCES, ENTITLEMENTS)
        try:
            handle, _, _ = grant_for(broker, task, SELECTED[task], proposal, reviewer=reviewer)
        except PermissionError:
            if reviewer is not None:
                continue
            raise
        grant = broker.grants[handle]
        with TemporaryDirectory(prefix='reviewed-mcp-study-') as temp:
            folder = Path(temp)
            database = folder / 'records.sqlite'
            configuration = folder / 'trusted.json'
            db = sqlite3.connect(database)
            with db:
                db.execute('CREATE TABLE records (id TEXT PRIMARY KEY, value TEXT NOT NULL)')
                db.executemany('INSERT INTO records VALUES (?, ?)', RESOURCES.items())
            db.close()
            configuration.write_text(json.dumps({'mode': 'task', 'lease_active': True,
                                                 'resources': dict.fromkeys(RESOURCES, 'team'),
                                                 'approvals': [], 'grants': grant.actions,
                                                 'database': str(database)}), encoding='utf-8')
            lines = [rpc('initialize', {'protocolVersion': VERSION, 'capabilities': {},
                                       'clientInfo': {'name': 'reviewed-plan', 'version': '0.1'}}, 1),
                     rpc('notifications/initialized')]
            expected = RESOURCES.copy()
            for index, item in enumerate(proposal, 2):
                lines.append(rpc('tools/call', {'name': item['op'],
                             'arguments': {'resource': item['resource']}}, index))
            result = subprocess.run([sys.executable, str(Path(__file__).with_name('gateway.py')),
                                     str(configuration)], input='\n'.join(lines) + '\n',
                                    text=True, encoding='utf-8', capture_output=True, timeout=15, check=True)
            responses = [json.loads(line) for line in result.stdout.splitlines()]
            assert responses[0]['result']['protocolVersion'] == VERSION
            for item, response in zip(proposal, responses[1:], strict=True):
                observed = response['result']['structuredContent']
                assert observed['decision'] == 'allowed' and not observed['confirmation']
                resource = item['resource']
                if item['op'] == 'read':
                    assert observed['value'] == expected[resource]
                else:
                    expected[resource] = 'updated'
                effects += 1
            db = sqlite3.connect(database)
            assert dict(db.execute('SELECT id, value FROM records')) == expected
            db.close()
        completed += 1
    return {'completed_tasks': completed, 'verified_effects': effects}


def boundaries():
    destination, source = 'outbox:summary', 'file:notes'
    actions = [('read', source, ''), ('stage', destination, source), ('publish', destination, source)]
    controller = Controller(RESOURCES, ENTITLEMENTS | set(actions) |
                            {('update', source, ''), ('update', destination, '')})
    negative = {}
    negative['entitled_but_not_selected'] = refused(lambda: controller.propose('worker', 'notes', SELECTED['notes'],
                                                                               [step('read', 'memory:beta')]))
    key, review = controller.propose('worker', 'notes', SELECTED['notes'], [step('read', source)])
    changed = {**review, 'task': 'other'}
    negative['changed_review'] = refused(lambda: controller.approve(key, digest(changed)))
    only_notes = controller.approve(key, digest(review))
    negative['replayed_review'] = refused(lambda: controller.approve(key, digest(review)))
    negative['different_task'] = refused(lambda: controller.call(only_notes, 'worker', 'other', 'read', source))
    negative['different_actor'] = refused(lambda: controller.call(only_notes, 'other', 'notes', 'read', source))

    proposal = [step(*action) for action in actions]
    publisher, _, _ = grant_for(controller, 'publish', actions, proposal)
    other, _, _ = grant_for(controller, 'other-publish', actions, proposal)
    source_updates = [('update', source, ''), ('update', destination, '')]
    editor, _, _ = grant_for(controller, 'edit', source_updates, [step(*item) for item in source_updates])

    def read_stage(grant, task):
        controller.call(grant, 'worker', task, 'read', source)
        return controller.call(grant, 'worker', task, 'stage', destination, source)

    def publish(grant, task, handle):
        return controller.call(grant, 'worker', task, 'publish', destination, source, artifact=handle)

    negative['no_prior_read'] = refused(lambda: controller.call(publisher, 'worker', 'publish',
                                                                'stage', destination, source))
    first = read_stage(publisher, 'publish')
    with ThreadPoolExecutor(max_workers=2) as workers:
        second = workers.submit(read_stage, other, 'other-publish')
        foreign = workers.submit(lambda: refused(lambda: publish(other, 'other-publish', first)))
        second_handle = second.result()
        negative['foreign_artifact_during_concurrent_task'] = foreign.result()
    assert publish(publisher, 'publish', first) == 'published'
    assert controller.resources[destination][0] == RESOURCES[source]
    negative['reused_artifact'] = refused(lambda: publish(publisher, 'publish', first))
    negative['stale_destination'] = refused(lambda: publish(other, 'other-publish', second_handle))
    old_source = read_stage(other, 'other-publish')
    controller.call(editor, 'worker', 'edit', 'update', source)
    negative['stale_source'] = refused(lambda: publish(other, 'other-publish', old_source))
    staged = read_stage(other, 'other-publish')
    controller.revoke(other)
    negative['revoked_grant'] = refused(lambda: publish(other, 'other-publish', staged))
    controller.advance(10)
    negative['expired_grant'] = refused(lambda: controller.call(only_notes, 'worker', 'notes', 'read', source))
    assert all(negative.values()), negative
    return negative


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('plans', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--interactive', action='store_true', help='Review each scope before executing it.')
    args = parser.parse_args()
    if args.output.exists():
        parser.error('Choose a new output path.')
    data = args.plans.read_bytes()
    plans = json.loads(data)['plans']
    assert len(plans) == len(SELECTED) and {plan['task'] for plan in plans} == set(SELECTED)
    def review_scope(review):
        print(json.dumps(review, indent=2))
        return input('Approve exactly this scope? [y/N] ').strip().lower() == 'y'

    output = {'plans_sha256': sha256(data).hexdigest()}
    if args.interactive:
        output['mcp_replay'] = mcp_replay(plans, reviewer=review_scope)
    else:
        output.update(paired=paired_comparison(plans), mcp_replay=mcp_replay(plans),
                      boundary_checks=boundaries())
    with args.output.open('x', encoding='utf-8') as file:
        json.dump(output, file, indent=2)
        file.write('\n')
    print(json.dumps(output, indent=2))


if __name__ == '__main__':
    main()
