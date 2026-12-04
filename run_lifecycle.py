"""Compare scope replacement and test revocation at a pending operation's commit."""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from threading import Event

from grant_study import Controller, grant_for, refused, step


OLD = ('read', 'file:old', '')
NEW = ('read', 'file:new', '')


def compare():
    rows = {}
    for mode in ('accumulate', 'per_call', 'refreshed_static', 'dynamic'):
        controller = Controller({'file:old': 'old record', 'file:new': 'new record'}, {OLD, NEW})
        active = None
        catalog = set()
        prompts = 0

        def review(action):
            nonlocal active, catalog
            if active:
                controller.revoke(active)
            active, _, _ = grant_for(controller, 'rotation', [action], [step(*action)])
            if mode == 'accumulate':
                catalog.add(action)
            elif mode == 'refreshed_static':
                catalog = {action}

        def confirm(*_):
            nonlocal prompts
            prompts += 1
            return True

        def read(action):
            if mode in ('accumulate', 'refreshed_static'):
                if action not in catalog:
                    raise PermissionError('configured scope')
                return controller.apply_routine(*action[:2])
            return controller.call(active, 'worker', 'rotation', *action,
                                   confirm=confirm if mode == 'per_call' else None)

        review(OLD)
        first = read(OLD) == 'old record'
        assert refused(lambda: read(NEW))
        review(NEW)
        old_effect = not refused(lambda: read(OLD))
        second = read(NEW) == 'new record'
        rows[mode] = {'authorized_phases_completed': first + second, 'initial_outside_denied': True,
                      'retired_scope_effects': int(old_effect), 'reviews': 2, 'extra_prompts': prompts}
    assert rows['accumulate']['retired_scope_effects'] == 1
    assert not any(rows[mode]['retired_scope_effects'] for mode in ('per_call', 'refreshed_static', 'dynamic'))
    return rows


def pending_commit():
    action = ('update', 'memory:current', '')
    controller = Controller({'memory:current': 'original'}, {action})
    grant, _, _ = grant_for(controller, 'pending', [action], [step(*action)])
    waiting = Event()
    resume = Event()

    def confirm(*_):
        waiting.set()
        if not resume.wait(5):
            raise RuntimeError('timed out waiting for the test controller')
        return True

    with ThreadPoolExecutor(max_workers=1) as pool:
        operation = pool.submit(refused, lambda: controller.call(grant, 'worker', 'pending',
                                *action, confirm=confirm))
        try:
            assert waiting.wait(5)
            controller.revoke(grant)
        finally:
            resume.set()
        blocked = operation.result(timeout=5)
    unchanged = controller.resources['memory:current'] == ('original', 0)
    assert blocked and unchanged
    return {'revoked_while_confirmation_pending': True, 'commit_denied': blocked, 'value_unchanged': unchanged}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    data = {'scope_replacement': compare(), 'pending_operation': pending_commit()}
    with args.output.open('x', encoding='utf-8') as output:
        json.dump(data, output, indent=2)
        output.write('\n')
