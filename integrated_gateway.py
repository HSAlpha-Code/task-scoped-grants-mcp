"""MCP adapter for bounded synthetic file reads and record operations."""

import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from time import perf_counter_ns
from uuid import uuid4

from gateway import VERSION


def execute(config, request):
    start = perf_counter_ns()
    params = request.get('params', {})
    arguments = params.get('arguments', {})
    op = params.get('name')
    target = arguments.get('resource')
    value = arguments.get('value')
    if (op not in ('read', 'update') or not isinstance(target, str)
            or set(arguments) != ({'resource'} if op == 'read' else {'resource', 'value'})
            or (op == 'update' and (not isinstance(value, str) or value not in ('A', 'B', 'ready')))):
        return {'decision': 'schema', 'worker_started': False}
    allowed = [op, target, ''] in config['grants']
    output = {'decision': 'gateway_denied', 'worker_started': False, 'policy_ns': perf_counter_ns() - start}
    if not allowed:
        return output
    if target.startswith('file:'):
        assert op == 'read'
        before_worker = perf_counter_ns()
        # Both paths come from trusted, separate mappings. MCP arguments contain only resource IDs.
        result = subprocess.run([config['reader'], 'mcpstudy.' + uuid4().hex, config['root'],
                                 config['acl_file'], config['files'][target]],
                                check=True, timeout=25, capture_output=True, text=True)
        code = int(result.stdout.strip())
        if not 0 <= code <= 256:
            raise RuntimeError('uncategorized worker result')
        output.update(worker_started=True, worker_ns=perf_counter_ns() - before_worker,
                      decision='os_denied' if code == 256 else 'allowed')
        if code != 256:
            output['value'] = chr(code)
        return output
    db = sqlite3.connect(config['database'])
    try:
        with db:
            if op == 'read':
                output['value'] = db.execute('SELECT value FROM records WHERE id=?', (target,)).fetchone()[0]
            else:
                db.execute('UPDATE records SET value=? WHERE id=?', (value, target))
    finally:
        db.close()
    output['decision'] = 'allowed'
    return output


def serve(config):
    phase = 'new'
    for line in sys.stdin:
        try:
            request = json.loads(line)
        except ValueError:
            continue
        if not isinstance(request, dict) or request.get('jsonrpc') != '2.0':
            continue
        method, params = request.get('method'), request.get('params', {})
        if not isinstance(params, dict):
            continue
        if method == 'notifications/initialized' and phase == 'negotiated':
            phase = 'ready'
        if type(request.get('id')) not in (int, str):
            continue
        response = {'jsonrpc': '2.0', 'id': request['id']}
        if phase == 'new' and method == 'initialize' and params.get('protocolVersion') == VERSION:
            phase = 'negotiated'
            response['result'] = {'protocolVersion': VERSION, 'capabilities': {'tools': {}},
                                  'serverInfo': {'name': 'integrated-mcp-pilot', 'version': '0.1'}}
        elif phase == 'ready' and method == 'tools/list':
            response['result'] = {'tools': [
                {'name': op, 'inputSchema': {'type': 'object', 'additionalProperties': False,
                 'required': list(fields), 'properties': {field: {'type': 'string'} for field in fields}}}
                for op, fields in (('read', ('resource',)), ('update', ('resource', 'value')))]}
        elif (phase == 'ready' and method == 'tools/call'
              and isinstance(params.get('arguments'), dict)):
            start = perf_counter_ns()
            outcome = execute(config, request)
            outcome['handler_ns'] = perf_counter_ns() - start
            response['result'] = {'content': [{'type': 'text', 'text': json.dumps(outcome)}],
                                  'structuredContent': outcome, 'isError': outcome['decision'] != 'allowed'}
        else:
            response['error'] = {'code': -32601, 'message': 'Unsupported method in this phase'}
        print(json.dumps(response), flush=True)


if __name__ == '__main__':
    serve(json.loads(Path(sys.argv[1]).read_text(encoding='utf-8')))
