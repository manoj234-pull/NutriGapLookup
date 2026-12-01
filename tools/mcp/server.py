"""Minimal local MCP stdio server; no SDK install or remote service required.

Pinned protocol subset: initialize, notifications/initialized, ping, tools/list,
tools/call. No networking, credentials, resources, prompts or sampling.
"""
import json
import sys
from nutrition.assessment import assess, references
from nutrition.intake_totals import calculate_totals
from nutrition.protein_targets import protein_targets
from nutrition.food_catalog import search_foods
from nutrition.diary import assess_diary
from nutrition.diary_review import inspect_diary
# Read-only inspection and calculation tools. Each entry declares its inputs.
TOOLS = {
    'inspect_diary': (
        inspect_diary,
        {
            'patient': {'type': 'object'},
        },
        'Inspect recorded-day coverage and missing information; no diagnosis and no invented values.',
    ),
    'search_foods': (
        search_foods,
        {
            'query': {'type': 'string'},
        },
        'Find exact candidate descriptions in the verified public USDA composition source.',
    ),
    'assess_diary': (
        assess_diary,
        {
            'patient': {'type': 'object'},
        },
        'Calculate confirmed diary entries; missing information remains unknown.',
    ),
    'calculate_assessment': (
        assess,
        {
            'intake': {'type': 'object'},
        },
        'Calculate a conditional offline dietary assessment from structured observed records.',
    ),
    'calculate_totals': (
        calculate_totals,
        {
            'intake': {'type': 'object'},
        },
        'Sum observed nutrient contributions for one recorded day.',
    ),
    'get_applicable_targets': (
        references,
        {
            'age_years': {'type': 'number'},
            'sex_source_code': {'type': 'integer'},
        },
        'Get clinician-selected reference rows; individual eligibility is not inferred.',
    ),
    'calculate_protein_targets': (
        protein_targets,
        {
            'age_years': {'type': 'number'},
            'current_measured_weight_kg': {'type': ['number', 'null']},
            'sex': {'type': ['string', 'null']},
        },
        'Calculate separate measured-weight and reference-weight amounts.',
    ),
}

def main():
    initialized = False
    ready = False
    for line in sys.stdin:
        ident = None
        try:
            request = json.loads(line)
            ident = request.get('id')
            method = request.get('method')
            if not isinstance(request, dict) or request.get('jsonrpc') != '2.0':
                raise ValueError('Invalid JSON-RPC message')
            params = request.get('params', {})
            if method == 'notifications/initialized':
                ready = initialized
                continue
            if ident is None:
                continue
            if method == 'initialize':
                initialized = True
                result = {'protocolVersion': '2025-06-18', 'capabilities': {'tools': {'listChanged': False}}, 'serverInfo': {'name': 'pediatric-nutrition-tools', 'version': '0.1.0'}}
            elif method == 'ping':
                result = {}
            elif not ready:
                raise ValueError('Initialize first')
            elif method == 'tools/list':
                result = {'tools': [{'name': name, 'description': desc, 'inputSchema': {'type': 'object', 'properties': props, 'required': list(props), 'additionalProperties': False}} for name, (_, props, desc) in TOOLS.items()]}
            elif method == 'tools/call':
                name = params.get('name')
                args = params.get('arguments', {})
                if name not in TOOLS:
                    raise ValueError('Unknown tool')
                fn, props, _ = TOOLS[name]
                if not isinstance(args, dict) or set(args) != set(props):
                    raise ValueError('Tool arguments do not match schema')
                try:
                    value = fn(**args)
                    result = {'content': [{'type': 'text', 'text': json.dumps(value, allow_nan=False)}], 'isError': False}
                except (TypeError, ValueError, KeyError, AttributeError) as error:
                    result = {'content': [{'type': 'text', 'text': str(error)}], 'isError': True}
            else:
                print(json.dumps({'jsonrpc': '2.0', 'id': ident, 'error': {'code': -32601, 'message': 'Method not found'}}), flush=True)
                continue
            reply = {'jsonrpc': '2.0', 'id': ident, 'result': result}
        except (ValueError, TypeError, AttributeError) as error:
            reply = {'jsonrpc': '2.0', 'id': ident, 'error': {'code': -32602, 'message': str(error)}}
        print(json.dumps(reply, allow_nan=False), flush=True)
if __name__ == '__main__':
    main()
