"""Local JSON API and custom UI. Existing agents own routing; tools own math.

Only development cases are browsable. Human notes never change gold approvals.
"""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import hashlib
import json
import mimetypes
import os
from pathlib import Path
import threading
from urllib.parse import urlsplit, unquote, parse_qs
from uuid import uuid4
from time import perf_counter

from agents.benchmark_workflow import run

ROOT = Path(__file__).resolve().parents[1]
NOTES = ROOT / 'data/reviews/ui_notes.jsonl'
NOTES_LOCK = threading.Lock()
MODEL_LOCK = threading.Lock()


def read_json(path):
    return json.loads((ROOT / path).read_text(encoding='utf-8'))


def read_rows(path):
    return [json.loads(line) for line in (ROOT / path).read_text(encoding='utf-8').splitlines() if line.strip()]


def append_review(note):
    with NOTES_LOCK:
        NOTES.parent.mkdir(parents=True, exist_ok=True)
        with NOTES.open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(note, ensure_ascii=False, allow_nan=False) + '\n')


def validate_web_origin(host, origin):
    try:
        parsed = urlsplit('http://' + (host or ''))
        if parsed.hostname not in ('127.0.0.1', 'localhost', '::1') or parsed.username:
            return False
        if origin is None:
            return True
        source = urlsplit(origin)
        return source.scheme == 'http' and source.netloc == parsed.netloc
    except ValueError:
        return False


class CaseService:
    def __init__(self, *, trace_enabled=False):
        self.trace_enabled = trace_enabled
        folder = 'data/golden/nhanes_300_v1/'
        labels = read_rows(folder + 'expected_answers.jsonl')
        dev = {row['case_id'] for row in labels if row['split'] == 'development'}
        rows = read_rows(folder + 'inputs.jsonl')
        self.golden_records = {row['case_id']: row for row in rows}
        self.golden_expected = {row['case_id']: row for row in labels}
        self.decision_applications = {row['case_id']: row for row in read_rows(folder + 'decision_applications.jsonl')}
        self.records = {row['case_id']: row for row in rows if row['case_id'] in dev}
        self.dataset = {'total': len(rows), 'development': len(dev),
                        'reserved_validation': sum(row['split'] == 'reserved_validation' for row in labels),
                        'individual_clinical_approvals': 0}
        self.dataset['shared_rules_applied'] = len(self.decision_applications)
        self.predictions = {row['case_id']: row['output'] for row in
                            read_rows('data/evaluations/hybrid_v1_development/predictions.jsonl')}

    def bootstrap(self):
        return {'cases': [{'case_id': key, 'age_years': row['input']['age_years'],
                           'sex_label': {1: 'Male', 2: 'Female'}.get(row['input']['sex_source_code'], 'Unknown'),
                           'day_count': len(row['input']['recorded_days'])}
                          for key, row in self.records.items()],
                'dataset': self.dataset,
                'tracing': {'enabled': self.trace_enabled, 'project': os.getenv('LANGSMITH_PROJECT', 'pediatric-nutrition-gap')},
                'evaluation': {'report': read_json('data/evaluations/hybrid_v1_development/report.json'),
                               'scores': read_json('data/evaluations/hybrid_v1_development/scoring_v2/report.json')},
                'models': {role: os.environ.get(key, default) for role, key, default in [
                    ('router', 'ROUTER_MODEL', 'Qwen/Qwen3-30B-A3B-Instruct-2507'),
                    ('nutrition', 'NUTRITION_MODEL', 'openai/gpt-oss-120b'),
                    ('report', 'REPORT_MODEL', 'openai/gpt-oss-120b')]}}

    def case_detail(self, case_id):
        row = self.records[case_id]
        return {'case_id': case_id, 'input': row['input'], 'record': row,
                'saved_output': self.predictions.get(case_id)}

    def golden_catalog(self):
        return {'total': len(self.golden_records),
                'cases': [{'case_id': key, 'age_years': row['input']['age_years'],
                           'sex_label': {1: 'Male', 2: 'Female'}.get(row['input']['sex_source_code'], 'Unknown'),
                           'day_count': len(row['input']['recorded_days']),
                           'split': self.golden_expected[key]['split'], 'shared_rules_status': 'applied'}
                          for key, row in self.golden_records.items()],
                'rules': read_json('data/golden/nhanes_300_v1/decision_coverage.json')}

    def golden_detail(self, case_id):
        row = self.golden_records[case_id]
        return {'case_id': case_id, 'input': row['input'],
                'expected': self.golden_expected[case_id],
                'decision_application': self.decision_applications[case_id]}

    def assess(self, payload):
        if not isinstance(payload, dict) or set(payload) - {'case_id', 'mode', 'request'}:
            raise ValueError('Only case, mode and request are accepted.')
        case_id = payload.get('case_id')
        if not isinstance(case_id, str):
            raise ValueError('Select a development case.')
        intake = self.records[case_id]['input']
        mode = payload.get('mode', 'local')
        request = payload.get('request', 'Assess the supplied dietary records.')
        if mode not in ('local', 'model') or not isinstance(request, str) or len(request) > 2000:
            raise ValueError('Invalid assessment mode or request.')
        if mode == 'model':
            if not MODEL_LOCK.acquire(blocking=False):
                raise ValueError('An AI assessment is already running.')
            try:
                return self.execute(intake, case_id, mode, request)
            finally:
                MODEL_LOCK.release()
        return self.execute(intake, case_id, mode, request)

    def execute(self, intake, case_id, mode, request):
        if not self.trace_enabled:
            return run(intake, mode=mode, request=request)
        from tools.observability.tracing import CaseTrace, make_client
        project = os.getenv('LANGSMITH_PROJECT') or 'pediatric-nutrition-gap'
        client = make_client()
        trace = CaseTrace(client=client, project=project, case_id=case_id,
                          metadata={'environment': 'local_demo', 'mode': mode,
                                    'agent_version': 'request_coverage_v2',
                                    'missing_information_is_failure': False})
        started = perf_counter()
        with trace.case({'case_id': case_id, 'request': request, 'intake': intake}) as telemetry:
            result = run(intake, mode=mode, request=request, telemetry=telemetry)
            result['telemetry'] = {'enabled': True, 'status': 'sent', 'project': project,
                                   'trace_id': str(trace.root.id), 'url': trace.root.get_url()}
            result['total_latency_ms'] = (perf_counter()-started)*1000
            trace.finish(result)
        return result

    def save_review(self, payload):
        if not isinstance(payload, dict) or set(payload) != {'case_id', 'reviewer_role', 'decision', 'reason'}:
            raise ValueError('A review requires case, role, decision and reason.')
        if not isinstance(payload['case_id'], str) or payload['case_id'] not in self.records:
            raise ValueError('Select a development case to review.')
        if payload['reviewer_role'] not in ('Owner — clarity and workflow', 'Clinician — within my expertise', 'Owner', 'Clinician'):
            raise ValueError('Choose the review role.')
        if payload['decision'] not in ('Acceptable within review scope', 'Needs correction', 'Cannot decide', 'Outside my expertise', 'Acceptable'):
            raise ValueError('Choose the review decision.')
        if not isinstance(payload['reason'], str) or not payload['reason'].strip() or len(payload['reason']) > 8000:
            raise ValueError('Add the exact concern or reason (up to 8,000 characters).')
        note = dict(payload, review_id=str(uuid4()), recorded_at=datetime.now(timezone.utc).isoformat(),
                    status='recorded_note_pending_reconciliation', clinical_gold_approval=False)
        output = self.predictions[payload['case_id']]
        note['reviewed_output'] = {'run': 'hybrid_v1_development',
                                  'artifact': 'data/evaluations/hybrid_v1_development/predictions.jsonl',
                                  'sha256': hashlib.sha256(json.dumps(output, sort_keys=True, allow_nan=False).encode()).hexdigest()}
        append_review(note)
        return {'saved': True, 'review': note}

    def reviews(self):
        with NOTES_LOCK:
            rows = [json.loads(line) for line in NOTES.read_text(encoding='utf-8').splitlines() if line.strip()] if NOTES.exists() else []
        return {'reviews': rows}


class WebServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = os.name != "nt"  # Windows reuse can allow two servers on the same port.

    def __init__(self, address, service=None):
        self.service = service or CaseService()
        from controllers.patient_service import PatientService
        self.diary = PatientService()
        super().__init__(address, Handler)


class Handler(BaseHTTPRequestHandler):
    server_version = 'NutriGapLookup'

    def log_message(self, format, *args):
        pass

    def send_content(self, status, body, content_type='application/json; charset=utf-8'):
        if not isinstance(body, bytes):
            body = json.dumps(body, ensure_ascii=False, allow_nan=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Frame-Options', 'SAMEORIGIN')
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        if not validate_web_origin(self.headers.get('Host'), self.headers.get('Origin')):
            self.send_content(403, {'error': 'Use the local application address.'})
            return False
        return True

    def do_GET(self):
        if not self.allowed():
            return
        path = unquote(urlsplit(self.path).path)
        service = self.server.service
        try:
            if path == '/api/health':
                self.send_content(200, {'status': 'ok', 'ui': 'custom_web'})
            elif path == '/api/foods':
                query=parse_qs(urlsplit(self.path).query).get('q',[''])[0]
                if len(query)>200:raise ValueError('Use a short food description.')
                self.send_content(200, {'foods':self.server.diary.catalog.search(query)})
            elif path == '/api/patients':
                self.send_content(200, {'patients': self.server.diary.store.list()})
            elif path.startswith('/api/foods/'):
                self.send_content(200, {'food':self.server.diary.catalog.get(path.removeprefix('/api/foods/'))})
            elif path.startswith('/api/patient/report/'):
                self.send_content(200, {'report':self.server.diary.saved_report(path.removeprefix('/api/patient/report/'))})
            elif path.startswith('/api/patients/'):
                patient=self.server.diary.store.get(path.removeprefix('/api/patients/'))
                self.send_content(200, {'patient':patient})
            elif path == '/api/bootstrap':
                self.send_content(200, service.bootstrap())
            elif path == '/api/golden':
                self.send_content(200, service.golden_catalog())
            elif path == '/api/coverage':
                self.send_content(200, {'summary': read_json('data/golden/coverage_summary.json'),
                                        'cases': read_rows('data/golden/request_coverage.jsonl')})
            elif path == '/api/golden/export':
                self.send_content(200, (ROOT/'data/golden/nhanes_300_v1/golden_dataset_current.csv').read_bytes(), 'text/csv; charset=utf-8')
            elif path.startswith('/api/golden/'):
                self.send_content(200, service.golden_detail(path.removeprefix('/api/golden/')))
            elif path.startswith('/api/cases/'):
                self.send_content(200, service.case_detail(path.removeprefix('/api/cases/')))
            elif path == '/api/reviews':
                self.send_content(200, service.reviews())
            else:
                files = {'/': 'web/index.html', '/index.html': 'web/index.html',
                         '/clinical.js':'web/clinical.js', '/clinical.css':'web/clinical.css',
                         '/clinical-evidence.js':'web/clinical-evidence.js',
                         '/styles.css': 'web/styles.css', '/app.js': 'web/app.js',
                         '/web/styles.css': 'web/styles.css', '/web/app.js': 'web/app.js',
                         '/architecture': 'docs/architecture-walkthrough.html',
                         '/assets/architecture/clinical-illustrations.png': 'assets/architecture/clinical-illustrations.png'}
                target = files.get(path)
                if path in ('/','/index.html') and 'technical=1' not in urlsplit(self.path).query:
                    target='web/clinical.html'
                if target is None:
                    self.send_content(404, {'error': 'Page not found.'})
                else:
                    mime = mimetypes.guess_type(target)[0] or 'application/octet-stream'
                    content_type = mime + '; charset=utf-8' if mime.startswith('text/') or mime in ('application/javascript', 'application/json') else mime
                    self.send_content(200, (ROOT / target).read_bytes(), content_type)
        except KeyError:
            self.send_content(404, {'error': 'Development case not found. Reserved validation cases are protected.'})
        except ValueError as error:
            self.send_content(400, {'error':str(error)})
        except Exception:
            self.send_content(500, {'error': 'The local data could not be loaded. Check the application files.'})

    def do_POST(self):
        if not self.allowed():
            return
        path = urlsplit(self.path).path
        if path not in ('/api/assess', '/api/reviews', '/api/patients', '/api/patient/profile', '/api/patient/day', '/api/patient/add-day', '/api/patient/compare', '/api/patient/feedback'):
            self.send_content(404, {'error': 'Endpoint not found.'})
            return
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 65536:
                self.send_content(413, {'error': 'Request size must be between 1 and 65,536 bytes.'})
                return
            if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
                self.send_content(415, {'error': 'Send JSON data.'})
                return
            payload = json.loads(self.rfile.read(length))
            patient_actions={'/api/patients':self.server.diary.create,'/api/patient/profile':self.server.diary.profile,'/api/patient/day':self.server.diary.save_day,'/api/patient/add-day':self.server.diary.add_day,'/api/patient/compare':self.server.diary.compare,'/api/patient/feedback':self.server.diary.feedback}
            result = patient_actions[path](payload) if path in patient_actions else self.server.service.assess(payload) if path == '/api/assess' else self.server.service.save_review(payload)
            self.send_content(200, result)
        except KeyError:
            self.send_content(404, {'error': 'Development case not found. Reserved validation cases are protected.'})
        except (ValueError, TypeError) as error:
            self.send_content(400, {'error': str(error) if path.startswith('/api/patient') else 'Check the case, mode and required review fields. Use the local application controls.'})
        except Exception as error:
            self.send_content(502, {'error': f'The request could not complete ({type(error).__name__}). Check local configuration. No replacement result was generated.'})


def main():
    parser = argparse.ArgumentParser(description='NutriGapLookup local custom web application')
    parser.add_argument('--host', choices=['127.0.0.1', 'localhost'], default='127.0.0.1')
    parser.add_argument('--port', type=int, default=8501)
    args = parser.parse_args()
    from dotenv import load_dotenv
    load_dotenv(ROOT / '.env')
    server = WebServer((args.host, args.port), CaseService(trace_enabled=os.getenv('LANGSMITH_TRACING', 'true').lower() == 'true'))
    print(f'NutriGapLookup ready: http://{args.host}:{args.port}/', flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
