"""Shared model configuration, validated JSON responses, and call logging."""
import json
import os
from contextlib import nullcontext
from time import perf_counter
from agents.prompts import CHOICE_SUFFIX
from tools.observability.prompt_log import text_hash

def completion_options(model):
    if 'gpt-oss' in model:
        return {'max_completion_tokens': 1024, 'reasoning_effort': 'low'}
    return {'max_completion_tokens': 100}

def parse_selection(content, finish_reason, choices):
    if finish_reason != 'stop':
        raise ValueError('Incomplete model response.')
    parsed = json.loads(content or '{}')
    if set(parsed) != {'selection'} or parsed['selection'] not in choices:
        raise ValueError('Model returned an invalid selection.')
    return parsed['selection']

class ModelRoles:

    def __init__(self, telemetry=None):
        from dotenv import load_dotenv
        from openai import OpenAI
        load_dotenv()
        provider = os.getenv('LLM_PROVIDER', '').lower()
        if provider not in ('openai', 'nebius'):
            raise ValueError('Configure LLM_PROVIDER=openai or nebius in .env.')
        self.provider = provider
        key = os.getenv('OPENAI_API_KEY' if provider == 'openai' else 'NEBIUS_API_KEY')
        if not key:
            raise ValueError('The selected provider has no API key configured.')
        base = None if provider == 'openai' else os.getenv('NEBIUS_BASE_URL')
        if provider == 'nebius' and (not base):
            raise ValueError('Configure NEBIUS_BASE_URL explicitly.')
        self.models = {role: os.getenv(env) for role, env in [('router', 'ROUTER_MODEL'), ('nutrition', 'NUTRITION_MODEL'), ('report', 'REPORT_MODEL')]}
        if not all(self.models.values()):
            raise ValueError('Configure ROUTER_MODEL, NUTRITION_MODEL and REPORT_MODEL.')
        self.client = OpenAI(api_key=key, base_url=base, timeout=25, max_retries=0)
        self.trace = []
        self.telemetry = telemetry

    def structured(self, role, instruction, payload, schema, *, prompt_id):
        """Choose a real action or evidence set; retain the exact prompt and response."""
        from openai import APITimeoutError
        instruction += '\nReturn one JSON object matching this exact schema (no tool envelope or extra fields):\n' + json.dumps(schema)
        for attempt in (1, 2):
            try:
                fallback = (getattr(self, 'models', {}).get('nutrition')
                            if role == 'router' and attempt == 2 else None)
                return self._request(role, instruction, payload, schema,
                                     prompt_id=prompt_id, attempt=attempt, model_override=fallback)
            except APITimeoutError:
                # Retry only a missing provider response, never an invalid
                # decision. _request preserves both attempts in the trace.
                if attempt == 2:
                    raise

    def _request(self, role, instruction, payload, schema, *, prompt_id, choices=None, attempt=1, model_override=None):
        start = perf_counter()
        model = model_override or self.models[role]
        # A stalled small router must not hold the entire assessment for 50s.
        # Its second attempt uses the already-configured specialist model.
        request_timeout = 10 if role == 'router' and attempt == 1 and choices is None else 25
        messages = [{'role': 'system', 'content': instruction}, {'role': 'user', 'content': json.dumps(payload, allow_nan=False)}]
        settings = {'temperature': 0, **completion_options(model)}
        if role == 'report' and choices is None:
            settings['max_completion_tokens'] = 2048
        entry = {'role': role, 'prompt_id': prompt_id, 'system_prompt': instruction, 'prompt_sha256': text_hash(instruction), 'context': json.loads(messages[1]['content']), 'schema_sha256': text_hash(json.dumps(schema, sort_keys=True)), 'response_schema': schema, 'requested_model': model, 'model': None, 'provider': self.provider, 'settings': settings, 'raw_response': None, 'finish_reason': None, 'selection': None, 'tokens': None, 'status': 'error', 'error': None}
        entry['attempt'] = attempt
        entry['request_timeout_seconds'] = request_timeout
        entry['fallback_model_used'] = model_override is not None
        if choices is not None:
            entry['allowed_selections'] = list(choices)
        context = self.telemetry.child(role, 'llm', {'messages': messages}, {'ls_provider': self.provider, 'ls_model_name': model, 'prompt_id': prompt_id, 'prompt_sha256': entry['prompt_sha256']}) if self.telemetry else nullcontext({})
        try:
            with context as recorded:
                response = self.client.chat.completions.create(model=model, messages=messages, timeout=request_timeout, response_format={'type': 'json_schema', 'json_schema': {'name': role + ('_choice' if choices is not None else '_decision'), 'strict': True, 'schema': schema}}, **settings)
                choice = response.choices[0]
                entry.update(model=response.model, raw_response=choice.message.content, finish_reason=choice.finish_reason, tokens=response.usage.model_dump() if response.usage else None)
                if choice.finish_reason != 'stop':
                    raise ValueError('Incomplete model response.')
                value = json.loads(choice.message.content or '{}')
                if not isinstance(value, dict) or set(value) != set(schema['properties']):
                    raise ValueError('Invalid decision fields.')
                for key, rule in schema['properties'].items():
                    item = value[key]
                    if rule['type'] == 'string':
                        if not isinstance(item, str) or item not in rule['enum']:
                            raise ValueError('Invalid decision choice.')
                    elif rule['type'] == 'array':
                        if not isinstance(item, list) or len(item) > rule.get('maxItems', 100) or any((not isinstance(x, str) for x in item)):
                            raise ValueError('Invalid evidence list.')
                        if len(set(item)) != len(item) or any((x not in rule['items']['enum'] for x in item)):
                            raise ValueError('Invalid evidence ID.')
                entry.update(selection=value['selection'] if choices is not None else value, status='success')
                recorded['selection' if choices is not None else 'decision'] = entry['selection']
                if response.usage:
                    recorded['usage_metadata'] = {'input_tokens': response.usage.prompt_tokens, 'output_tokens': response.usage.completion_tokens, 'total_tokens': response.usage.total_tokens}
                return value
        except Exception as error:
            entry['error'] = type(error).__name__
            error.model_trace = self.trace
            raise
        finally:
            entry['latency_ms'] = (perf_counter() - start) * 1000
            self.trace.append(entry)

    def choose(self, role, instruction, payload, choices, *, prompt_id=None):
        """Historical benchmark interface, using the shared request transport."""
        schema = {'type': 'object', 'properties': {'selection': {'type': 'string', 'enum': choices}}, 'required': ['selection'], 'additionalProperties': False}
        return self._request(role, instruction + CHOICE_SUFFIX, payload, schema, prompt_id=prompt_id or 'inline', choices=choices)['selection']
