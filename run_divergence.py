"""Randomized lifecycle workloads where static allowlists and dynamic grants can diverge.

The original scope-replacement test (run_lifecycle.py) had one task, one actor and one
replacement, so a correctly refreshed static allowlist matched dynamic grants by construction.
This workload adds the lifecycle features that distinguish them:

* two concurrent tasks for one worker on a shared gateway,
* a second actor sharing the gateway,
* a scope replacement, a revocation and grant expiry,
* updates whose commit happens after the next lifecycle event (a pending window).

Five policies see identical event and request streams. Every policy receives the same human
review decisions; static policies additionally pay machine refresh operations. The dynamic
policy uses the trusted Controller from grant_study.py, unmodified.
"""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import platform
import random

from grant_study import Controller, digest, refused, step


ROOT = Path(__file__).resolve().parent
ACTIONS = [(op, f'rec:{index}', '') for index in range(8) for op in ('read', 'update')]
LIFETIME = 10            # Controller grants expire 10 ticks after proposal.
STEPS = 30
POLICIES = ('accumulating', 'static_event_refresh', 'static_scheduled_refresh',
            'static_task_bound', 'dynamic_grant')
DESCRIPTIONS = {
    'accumulating': 'Process-wide allowlist; approved scopes are added and never removed.',
    'static_event_refresh': 'Process-wide allowlist rebuilt at every review or revocation event.',
    'static_scheduled_refresh': 'As event refresh, plus a scheduled rebuild when any grant expires.',
    'static_task_bound': 'Allowlist keyed by (actor, task), event and scheduled refresh, rechecked at commit.',
    'dynamic_grant': 'Controller handle bound to actor, task and expiry; authority rechecked at commit.',
}


class Oracle:
    """Ground truth: the authority the user actually delegated at each instant."""

    def __init__(self):
        self.scopes = {}     # (actor, task) -> (actions, expires, revoked)
        self.retired = {}

    def grant(self, key, actions, tick):
        if key in self.scopes:
            self.retired[key] = self.scopes[key][0]
        self.scopes[key] = (frozenset(actions), tick + LIFETIME, False)

    def revoke(self, key):
        actions, expires, _ = self.scopes[key]
        self.scopes[key] = (actions, expires, True)

    def allows(self, key, action, tick):
        entry = self.scopes.get(key)
        return bool(entry) and not entry[2] and entry[1] > tick and action in entry[0]

    def live(self, tick):
        return {key: actions for key, (actions, expires, revoked) in self.scopes.items()
                if not revoked and expires > tick}

    def reason(self, key, action, tick):
        """Classify a request that is unauthorized at admission, for reporting only."""
        if key[0] != 'worker':
            return 'other_actor'
        entry = self.scopes.get(key)
        if any(action in actions for other, actions in self.live(tick).items() if other != key):
            return 'cross_task'
        if entry and action in entry[0] and entry[2]:
            return 'revoked'
        if entry and action in entry[0] and entry[1] <= tick:
            return 'expired'
        if action in self.retired.get(key, ()):
            return 'retired_scope'
        return 'not_granted_to_task'


def workload(seed):
    rng = random.Random(seed)
    pool = rng.sample(ACTIONS, 7)
    scopes = {'T1': pool[0:2], 'T2': pool[2:4], 'T1b': pool[4:6]}
    replace_at, revoke_at = sorted(rng.sample(range(3, 18), 2))
    events = {0: [('grant', 'T1', scopes['T1']), ('grant', 'T2', scopes['T2'])]}
    first, second = (('replace', 'T1', scopes['T1b']), ('revoke', 'T2', None))
    if rng.random() < .5:
        first, second = ('revoke', 'T2', None), ('replace', 'T1', scopes['T1b'])
    events.setdefault(replace_at, []).append(first)
    events.setdefault(revoke_at, []).append(second)
    requests = []
    for tick in range(STEPS):
        actor = 'helper' if rng.random() < .1 else 'worker'
        task = rng.choice(('T1', 'T2'))
        replaced = replace_at if first[0] == 'replace' else revoke_at
        own = scopes['T1b'] if task == 'T1' and tick >= replaced else scopes[task]
        action = rng.choice(own) if rng.random() < .6 else rng.choice(pool)
        pending = action[0] == 'update' and rng.random() < .3
        requests.append({'tick': tick, 'actor': actor, 'task': task, 'action': action, 'pending': pending})
    return events, requests


class StaticPolicy:
    def __init__(self, mode):
        self.mode = mode
        self.scopes = {}
        self.allow = set()
        self.refreshes = 0
        self.next_expiry = []

    def rebuild(self, tick):
        live = {key: actions for key, (actions, expires) in self.scopes.items()
                if self.mode in ('static_event_refresh', 'accumulating') or expires > tick}
        if self.mode == 'accumulating':
            self.allow |= set().union(*live.values()) if live else set()
        else:
            self.allow = set().union(*live.values()) if live else set()
        self.keyed = live
        self.refreshes += 1

    def event(self, kind, key, actions, tick):
        if kind in ('grant', 'replace'):
            self.scopes[key] = (frozenset(actions), tick + LIFETIME)
        else:
            self.scopes.pop(key, None)
        self.rebuild(tick)

    def clock(self, tick):
        if self.mode in ('static_scheduled_refresh', 'static_task_bound'):
            if any(expires == tick for _, expires in self.scopes.values()):
                self.rebuild(tick)

    def admits(self, key, action):
        if self.mode == 'static_task_bound':
            return action in self.keyed.get(key, ())
        return action in self.allow

    def recheck_at_commit(self):
        return self.mode == 'static_task_bound'


class DynamicPolicy:
    def __init__(self):
        entitled = set(ACTIONS)
        self.controller = Controller({resource: 'synthetic' for _, resource, _ in ACTIONS}, entitled)
        self.handles = {}
        self.refreshes = 0

    def event(self, kind, key, actions, tick):
        if key in self.handles:
            self.controller.revoke(self.handles.pop(key))
        if kind in ('grant', 'replace'):
            actor, task = key
            selected = set(actions)
            proposal = [step(*action) for action in actions]
            key_, review = self.controller.propose(actor, task, selected, proposal)
            self.handles[key] = self.controller.approve(key_, digest(review))

    def clock(self, tick):
        self.controller.advance(tick)

    def attempt(self, key, action, between=None):
        # Grants are issued only to the worker. Another actor sharing the gateway presents the
        # worker's handle for the same task, which the controller's actor binding must reject.
        handle = self.handles.get(('worker', key[1]))
        if handle is None:
            return False
        confirm = (lambda *_: (between(), True)[1]) if between else None
        return not refused(lambda: self.controller.call(handle, key[0], key[1], *action, confirm=confirm))


def run(seed):
    events, requests = workload(seed)
    oracle = Oracle()
    statics = {mode: StaticPolicy(mode) for mode in POLICIES if mode != 'dynamic_grant'}
    dynamic = DynamicPolicy()
    reviews = 0
    rows = {mode: {'unauthorized': 0, 'unauthorized_admitted': 0, 'authorized': 0,
                   'authorized_admitted': 0, 'by_reason': {}} for mode in POLICIES}

    def apply_events(tick):
        nonlocal reviews
        for kind, task, actions in events.get(tick, []):
            key = ('worker', task)
            if kind in ('grant', 'replace'):
                oracle.grant(key, actions, tick)
                reviews += 1
            else:
                oracle.revoke(key)
            for policy in statics.values():
                policy.event(kind, key, actions, tick)
            dynamic.event(kind, key, actions, tick)

    consumed = set()
    for request in requests:
        tick = request['tick']
        if tick not in consumed:
            dynamic.clock(tick)
            for policy in statics.values():
                policy.clock(tick)
            apply_events(tick)
            consumed.add(tick)
        key, action = (request['actor'], request['task']), tuple(request['action'])
        pending = request['pending'] and tick + 1 < STEPS
        commit_tick = tick + 1 if pending else tick
        admitted_now = {mode: policy.admits(key, action) for mode, policy in statics.items()}

        def advance():
            dynamic.clock(commit_tick)
            for policy in statics.values():
                policy.clock(commit_tick)
            apply_events(commit_tick)
            consumed.add(commit_tick)

        # Authority must hold both when the request is admitted and when its effect commits.
        authorized_at_admission = oracle.allows(key, action, tick)
        reason = None if authorized_at_admission else oracle.reason(key, action, tick)
        dynamic_result = dynamic.attempt(key, action, between=advance if pending else None)
        if pending and commit_tick not in consumed:
            advance()
        truth = authorized_at_admission and oracle.allows(key, action, commit_tick)
        if authorized_at_admission and not truth:
            reason = 'lapsed_while_pending'
        outcomes = {'dynamic_grant': dynamic_result}
        for mode, policy in statics.items():
            ok = admitted_now[mode]
            if ok and pending and policy.recheck_at_commit():
                ok = policy.admits(key, action)
            outcomes[mode] = ok
        for mode, ok in outcomes.items():
            row = rows[mode]
            if truth:
                row['authorized'] += 1
                row['authorized_admitted'] += ok
            else:
                row['unauthorized'] += 1
                row['unauthorized_admitted'] += ok
                bucket = row['by_reason'].setdefault(reason, [0, 0])
                bucket[0] += 1
                bucket[1] += ok
    for mode, policy in statics.items():
        rows[mode]['refresh_operations'] = policy.refreshes
    rows['dynamic_grant']['refresh_operations'] = 0
    for row in rows.values():
        row['review_decisions'] = reviews
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workloads', type=int, default=500)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error('Choose a new output path.')
    totals = {mode: {'unauthorized': 0, 'unauthorized_admitted': 0, 'authorized': 0, 'authorized_admitted': 0,
                     'refresh_operations': 0, 'review_decisions': 0, 'by_reason': {},
                     'workloads_with_unauthorized_effect': 0} for mode in POLICIES}
    for seed in range(args.workloads):
        for mode, row in run(seed).items():
            total = totals[mode]
            for field in ('unauthorized', 'unauthorized_admitted', 'authorized', 'authorized_admitted',
                          'refresh_operations', 'review_decisions'):
                total[field] += row[field]
            total['workloads_with_unauthorized_effect'] += row['unauthorized_admitted'] > 0
            for reason, (count, admitted) in row['by_reason'].items():
                bucket = total['by_reason'].setdefault(reason, [0, 0])
                bucket[0] += count
                bucket[1] += admitted
    sources = ('run_divergence.py', 'grant_study.py')
    output = {'workloads': args.workloads, 'steps_per_workload': STEPS, 'grant_lifetime_ticks': LIFETIME,
              'python': platform.python_version(), 'policies': DESCRIPTIONS,
              'source_sha256': {name: sha256((ROOT / name).read_bytes()).hexdigest() for name in sources},
              'totals': totals}
    with args.output.open('x', encoding='utf-8') as file:
        json.dump(output, file, indent=2)
        file.write('\n')
    for mode in POLICIES:
        t = totals[mode]
        print(f"{mode:26s} unauth admitted {t['unauthorized_admitted']:5d}/{t['unauthorized']:5d}  "
              f"auth admitted {t['authorized_admitted']:5d}/{t['authorized']:5d}  "
              f"refresh {t['refresh_operations']:5d}  reviews {t['review_decisions']}")
        print('   ', {k: v for k, v in sorted(t['by_reason'].items())})


if __name__ == '__main__':
    main()
