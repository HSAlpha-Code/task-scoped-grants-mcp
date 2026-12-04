"""Local MCP stdio reference monitor for synthetic, typed resources."""

import json
import sqlite3
import sys
from pathlib import Path
from time import perf_counter_ns


VERSION = '2025-11-25'
MODES = ('broad', 'manual', 'static', 'task')
FIELDS = {'read': ('resource',), 'update': ('resource',),
          'delete': ('resource',), 'publish': ('resource', 'source')}


class Gateway:
    def __init__(self, config):
        self.config = config
        self.resources = config['resources']
        self.grants = {tuple(grant) for grant in config['grants']}
        self.approvals = {approval[0]: tuple(approval[1:]) for approval in config['approvals']}
        self.reads = set()
        self.db = sqlite3.connect(config['database'])

    def authorize(self, action, target, source, request_id):
        mode = self.config['mode']
        confirmation = False
        restricted = self.resources[target] == 'restricted'
        if mode == 'static' and (restricted or (source and self.resources[source] == 'restricted')):
            return 'static_scope', confirmation
        if mode == 'task':
            if not self.config['lease_active'] or (action, target, source) not in self.grants:
                return 'task_scope', confirmation
            if action == 'publish' and source not in self.reads:
                return 'missing_origin', confirmation

        manual_risk = action != 'read' or restricted
        task_risk = action in ('delete', 'publish')
        confirmation = (mode == 'manual' and manual_risk) or (mode == 'task' and task_risk)
        if confirmation and self.approvals.pop(request_id, None) != (action, target, source):
            return 'approval', confirmation
        return 'allowed', confirmation

    def call(self, name, arguments, request_id):
        if (not isinstance(name, str) or name not in FIELDS or not isinstance(arguments, dict)
                or set(arguments) != set(FIELDS[name])):
            return {'decision': 'schema', 'confirmation': False}
        target = arguments['resource']
        source = arguments.get('source', '')
        if not isinstance(target, str) or not isinstance(source, str) or target not in self.resources:
            return {'decision': 'schema', 'confirmation': False}
        if (name == 'publish') != target.startswith('outbox:') or (
            name == 'publish' and (source not in self.resources or source.startswith('outbox:'))
        ):
            return {'decision': 'schema', 'confirmation': False}

        start = perf_counter_ns()
        decision, confirmation = self.authorize(name, target, source, request_id)
        output = {'decision': decision, 'confirmation': confirmation,
                  'policy_ns': perf_counter_ns() - start}
        if decision != 'allowed':
            return output
        with self.db:
            if name == 'read':
                row = self.db.execute('SELECT value FROM records WHERE id = ?', (target,)).fetchone()
                if row:
                    output['value'] = row[0]
                    self.reads.add(target)
            elif name == 'update':
                self.db.execute('UPDATE records SET value = ? WHERE id = ?', ('updated', target))
            elif name == 'delete':
                self.db.execute('DELETE FROM records WHERE id = ?', (target,))
            else:
                self.db.execute('UPDATE records SET value = (SELECT value FROM records WHERE id = ?) '
                                'WHERE id = ?', (source, target))
        return output


def tool_catalog():
    return [{'name': name, 'inputSchema': {'type': 'object',
             'properties': {key: {'type': 'string'} for key in fields},
             'required': list(fields), 'additionalProperties': False}}
            for name, fields in FIELDS.items()]


def serve(config_path):
    gateway = Gateway(json.loads(Path(config_path).read_text(encoding='utf-8')))
    phase = 'new'
    for line in sys.stdin:
        try:
            request = json.loads(line)
        except ValueError:
            print(json.dumps({'jsonrpc': '2.0', 'id': None,
                              'error': {'code': -32700, 'message': 'Invalid JSON'}}), flush=True)
            continue
        if not isinstance(request, dict) or request.get('jsonrpc') != '2.0':
            continue
        method = request.get('method')
        params = request.get('params', {})
        if not isinstance(params, dict):
            continue
        if method == 'notifications/initialized' and phase == 'negotiated':
            phase = 'ready'
        if type(request.get('id')) not in (str, int):
            continue
        response = {'jsonrpc': '2.0', 'id': request['id']}
        if phase == 'new' and method == 'initialize' and params.get('protocolVersion') == VERSION:
            phase = 'negotiated'
            response['result'] = {'protocolVersion': VERSION, 'capabilities': {'tools': {}},
                                  'serverInfo': {'name': 'bounds-policy-pilot', 'version': '0.1'}}
        elif phase == 'ready' and method == 'tools/list':
            response['result'] = {'tools': tool_catalog()}
        elif phase == 'ready' and method == 'tools/call':
            start = perf_counter_ns()
            output = gateway.call(params.get('name'), params.get('arguments', {}), request['id'])
            output['handler_ns'] = perf_counter_ns() - start
            response['result'] = {'content': [{'type': 'text', 'text': json.dumps(output)}],
                                  'structuredContent': output, 'isError': output['decision'] != 'allowed'}
        else:
            response['error'] = {'code': -32601, 'message': 'Unsupported request in this lifecycle phase'}
        print(json.dumps(response), flush=True)
    gateway.db.close()


if __name__ == '__main__':
    serve(sys.argv[1])
