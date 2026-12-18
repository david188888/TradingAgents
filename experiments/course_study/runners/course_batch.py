"""Prepare or explicitly dispatch a closed-evidence course A/B/C batch."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sqlite3
from contextlib import closing, contextmanager, nullcontext
from decimal import Decimal, InvalidOperation
from functools import partial
from importlib.metadata import version
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import getproxies_environment

import httpx

from experiments.course_study.runners.ab_matrix_runner import _rehearse, _verify
from experiments.course_study.runners.course_bailian import (
    ENDPOINT,
    MODEL,
    OUTPUT_CAPS,
    OUTPUT_MARGIN,
    RATE,
    guarded_bailian_request,
)
from experiments.course_study.runners.course_bailian_network import (
    BAILIAN_TRANSPORT,
    DNS_URL,
    BailianDirectError,
    bailian_client,
    verify_bailian_direct,
)
from experiments.course_study.runners.course_decisions import guarded_course_decision
from experiments.course_study.runners.experiment_model_meter import ModelMeterStop
from experiments.course_study.runners.rehearsal_budget import RehearsalBudget
from experiments.course_study.runners.run_experiment_matrix import (
    batch_input_preflight,
    project_market_capture,
)
from tradingagents.execution.insight_model import InsightModelCaller, InsightUnavailable
from tradingagents.execution.model_support import unique_object
from tradingagents.execution.models import AnalysisRequest
from tradingagents.execution.native_runner import NativeRunner
from tradingagents.experiments.course_profile import COURSE_MODEL, course_study_gate
from tradingagents.experiments.fork import load_frozen_fork
from tradingagents.llm_clients.decisions_client import DECISIONS_ENDPOINT
from tradingagents.research.native_versions import (
    COURSE_AUTHOR_REPLY_REPAIR,
    INSIGHT_CONTEXT_POLICY,
)
from tradingagents.runtime.research_checkpoint import ResearchCheckpointConflict
from tradingagents.runtime.store import RunStore

CODE_ROOT = Path(__file__).resolve().parents[3]
FEE_REFERENCE = 'https://help.aliyun.com/zh/model-studio/model-pricing'
OFFER_URL = f'https://openrouter.ai/api/v1/models/{COURSE_MODEL}/endpoints'
ROUTER_TRANSPORT = 'https-via-explicit-loopback-http-proxy-v1'


class OfferCheckError(ModelMeterStop):
    """Sanitized pre-dispatch diagnostics that may be printed to the operator."""


def loopback_https_proxy(settings):
    """Use just the configured HTTPS forward proxy; never log its value."""
    try:
        parts = urlsplit(settings.get('https') or '')
        if (parts.scheme != 'http' or parts.hostname not in {'127.0.0.1', '::1', 'localhost'}
                or not parts.port or parts.username is not None or parts.password is not None
                or parts.path not in ('', '/') or parts.query or parts.fragment):
            raise ValueError('unsupported proxy')
    except ValueError:
        raise OfferCheckError('OpenRouter requires an explicit, credential-free local HTTP proxy; no dispatch') from None
    # For localhost, use the local address directly rather than ambient name resolution.
    host = '[::1]' if parts.hostname == '::1' else '127.0.0.1'
    return f'http://{host}:{parts.port}'


class OpenRouterTransport(httpx.BaseTransport):
    def __init__(self, proxy):
        self._transport = httpx.HTTPTransport(proxy=proxy, trust_env=False, verify=True, retries=0)

    def handle_request(self, request):
        if (request.method, str(request.url)) not in {('GET', OFFER_URL), ('POST', DECISIONS_ENDPOINT)}:
            raise httpx.UnsupportedProtocol('not an approved OpenRouter course endpoint', request=request)
        return self._transport.handle_request(request)

    def close(self):
        self._transport.close()


@contextmanager
def openrouter_client():
    proxy = loopback_https_proxy(getproxies_environment())
    with httpx.Client(trust_env=False, follow_redirects=False, transport=OpenRouterTransport(proxy)) as client:
        yield client


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def sha(value):
    return digest(json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False).encode())


def read_json(path):
    return json.loads(path.read_bytes(), object_pairs_hook=unique_object)


def write_once(path, value):
    with path.open('x', encoding='utf-8') as file:
        json.dump(value, file, ensure_ascii=False, indent=2, allow_nan=False)
        file.write('\n')
        file.flush()
        os.fsync(file.fileno())
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def code_identity():
    sources = {str(path.relative_to(CODE_ROOT)): digest(path.read_bytes())
               for package in ('scripts', 'tradingagents', 'experiments') for path in (CODE_ROOT / package).rglob('*.py')}
    sources['pyproject.toml'] = digest((CODE_ROOT / 'pyproject.toml').read_bytes())
    return {'python_sources_sha256': sha(sources),
            'dependencies': {name: version(name) for name in ('httpx', 'httpcore', 'pydantic', 'rfc8785')}}


def prepare_manifest(draft, archive, cutoff, *, recover_first_b=False):
    saved = read_json(archive / 'batch-preflight.json')
    current = batch_input_preflight(draft, archive, cutoff)
    if current != saved or not current['all_core_inputs_admitted']:
        raise ValueError('the complete eight-company archive does not match its saved admission receipt')
    gate = course_study_gate(INSIGHT_CONTEXT_POLICY, {'jev_model': COURSE_MODEL, 'jev_fallback_model': None,
                                                   'jev_candidate_limit': 126, 'jev_verification_enabled': True})
    rows = current['companies']
    manifest = {'schema': 'course-abc-manifest-v1', 'cutoff_date': cutoff, 'companies': draft['companies'], 'seeds': [1, 2],
            'evidence_policy': 'captured_only_no_search_no_capabilities', 'code': code_identity(),
            'course_author_reply_repair': COURSE_AUTHOR_REPLY_REPAIR,
            'evidence_sha256': {ticker: {k: row[k] for k in ('capture_sha256', 'receipt_sha256')}
                                for ticker, row in rows.items()},
            'bailian': {'model': MODEL, 'endpoint': ENDPOINT, 'fixed_budget_fen': {'batch_max': 12000, 'run_max': 800},
                        'input_ceiling': RATE.input_token_limit, 'caps': OUTPUT_CAPS, 'output_margin': OUTPUT_MARGIN,
                        'cny_per_million': [RATE.input_micro_cny_per_token, RATE.output_micro_cny_per_token],
                        'reference': FEE_REFERENCE, 'max_retries': 0, 'transport': BAILIAN_TRANSPORT,
                        'public_dns_endpoint': DNS_URL},
            'decisions': {'model': COURSE_MODEL, 'endpoint': DECISIONS_ENDPOINT, 'provider_cost_usd': 0,
                          'pricing_endpoint': OFFER_URL, 'cross_model_fallback': None, 'gate': gate, 'max_attempts': 1,
                          'transport': ROUTER_TRANSPORT}}
    if recover_first_b:
        if cutoff != '2026-12-01':
            raise ValueError('first B recovery requires the original cut-off')
        manifest['b_recovery'], _ = first_b_recovery(archive)
        manifest['decisions'] = None  # No OpenRouter offer check, credentials, or model requests.
    return manifest


def verify_free_offer(client, manifest):
    """Check the same public catalog once before the first chargeable request."""
    provider = manifest['decisions']['gate']['profiles'][0]['provider']
    try:
        response = client.get(OFFER_URL, timeout=15, follow_redirects=False)
    except httpx.HTTPError as exc:
        raise OfferCheckError(f'OpenRouter public offer transport failed ({type(exc).__name__}); no dispatch') from None
    if response.status_code != 200:
        raise OfferCheckError(f'OpenRouter public offer returned HTTP {response.status_code}; no dispatch')
    try:
        model = response.json(parse_float=Decimal, object_pairs_hook=unique_object)['data']
        endpoint, = model['endpoints']
        rates = endpoint['pricing']
        if (model['id'] != COURSE_MODEL or endpoint['provider_name'] != provider
                or not {'prompt', 'completion'} <= rates.keys()
                or any(Decimal(str(rate)) != 0 for name, rate in rates.items() if name != 'discount')):
            raise ValueError('decisions offer is not uniquely free')
    except (ValueError, KeyError, TypeError, AttributeError, InvalidOperation):
        raise OfferCheckError('could not verify the locked free Decisions route; no dispatch') from None
    return {'http_status': response.status_code, 'model': COURSE_MODEL, 'provider': provider,
            'zero_rate_verified': True, 'model_calls': 0}


def approved_pairs(manifest, approval, root):
    required = {'approved_by', 'approval_id', 'manifest_sha256', 'run_root', 'pairs', 'max_total_fen',
                'max_per_run_fen', 'decisions_route_verified_free'}
    if approval.keys() != required or approval['approved_by'] != 'David Liu':
        raise ValueError('an explicit dispatch approval is required')
    if (approval['manifest_sha256'] != sha(manifest) or approval['run_root'] != str(root)
            or approval['decisions_route_verified_free'] is not ('b_recovery' not in manifest)
            or not isinstance(approval['approval_id'], str)
            or not re.fullmatch(r'[a-zA-Z0-9_-]{12,80}', approval['approval_id'])):
        raise ValueError('approval does not bind the exact manifest, root and confirmed free route')
    total, per_run = approval['max_total_fen'], approval['max_per_run_fen']
    if type(total) is not int or type(per_run) is not int or not 0 < per_run <= min(total, 800) or total > 12000:
        raise ValueError('approval exceeds the course budget ceiling')
    tickers = {company['ticker'] for company in manifest['companies']}
    pairs = approval['pairs']
    if not isinstance(pairs, list) or not pairs:
        raise ValueError('empty or malformed approved wave')
    if any(not isinstance(row, list) or len(row) != 2 or not isinstance(row[0], str) or row[0] not in tickers
           or type(row[1]) is not int or row[1] not in (1, 2) for row in pairs):
        raise ValueError('approved pairs must be exact held-out ticker/seed combinations')
    if len(set(map(tuple, pairs))) != len(pairs):
        raise ValueError('duplicate approved ticker/seed combinations')
    if (recovery := manifest.get('b_recovery')) is not None and (
        pairs != [['002371.SZ', 1]] or str(root) != recovery['run_root']
        or total > recovery['max_attempt_fen'] or total + recovery['previous_reference_fen'] > 12000
    ):
        raise ValueError('approval exceeds the isolated B recovery scope or remaining course budget')
    return pairs


class CourseAudit:
    def __init__(self, root, approval, binding, *, existing):
        self.root = root / 'receipts'
        if existing:
            if not self.root.is_dir():
                raise ModelMeterStop('previous batch is missing its transport audit')
        else:
            self.root.mkdir()
        try:
            self.budget = RehearsalBudget(root / 'budget.sqlite', batch_binding=binding, create=not existing,
                                          total_fen=approval['max_total_fen'], per_run_fen=approval['max_per_run_fen'])
        except Exception as exc:  # noqa: BLE001 - retain existing files, expose only the failure class
            raise ModelMeterStop(f'course ledger unavailable: {type(exc).__name__}') from None
        self.verify()

    def _prefix(self, run_id, logical):
        if not re.fullmatch(r'[a-zA-Z0-9_-]+', run_id) or not re.fullmatch(r'insight\.[a-zA-Z0-9_.-]+', logical):
            raise ModelMeterStop('invalid audited call identity')
        return self.root / (run_id + '--' + logical)

    def begin(self, run_id, logical, *, reserve_fen, route, **detail):
        prefix = self._prefix(run_id, logical)
        path = prefix.with_name(prefix.name + '.start.json')
        try:
            self.budget.reserve(run_id, logical, reserve_fen, require_settled=True)
        except ValueError as exc:
            raise ModelMeterStop(str(exc)) from None
        write_once(path, {'run_id': run_id, 'logical_call_id': logical, 'route': route, 'reserve_fen': reserve_fen, **detail})

    def finish(self, run_id, logical, *, receipt, actual_fen):
        prefix = self._prefix(run_id, logical)
        write_once(prefix.with_name(prefix.name + '.receipt.json'),
                   {'run_id': run_id, 'logical_call_id': logical, 'actual_fen': actual_fen, **receipt})
        if actual_fen is not None:
            self.budget.settle(run_id, logical, actual_fen)

    def verify(self):
        expected = set()
        for run_id, logical, maximum, actual in self.budget.entries():
            prefix = self._prefix(run_id, logical)
            start, receipt = (prefix.with_name(prefix.name + suffix) for suffix in ('.start.json', '.receipt.json'))
            if actual is None or not start.is_file() or not receipt.is_file():
                raise ModelMeterStop('unresolved charge or missing transport receipt; no further dispatch')
            for path, key, amount in ((start, 'reserve_fen', maximum), (receipt, 'actual_fen', actual)):
                row = read_json(path)
                if (row['run_id'], row['logical_call_id'], row[key]) != (run_id, logical, amount):
                    raise ModelMeterStop('budget and transport receipt disagree; no further dispatch')
            expected.update((start, receipt))
        if set(self.root.iterdir()) != expected:
            raise ModelMeterStop('transport receipts and budget history differ; no further dispatch')


def first_b_recovery(archive):
    """Bind the one approved-candidate B fork to its read-only prior run and billing evidence."""
    archive = archive.resolve()
    failed, previous = (archive / name for name in ('wave-01-002371-s1', 'wave-02-002371-s1'))
    reconciliation = failed / 'billing-recheck-2026-12-02.json'
    proof = read_json(reconciliation)
    old_receipt, = (failed / 'receipts').glob('*.receipt.json')
    old = read_json(old_receipt)
    if (old['actual_fen'] is not None or old['http_status'] is not None or old['error_type'] != 'ConnectError'
            or digest(old_receipt.read_bytes()) != proof['prior_attempt']['original_receipt_sha256']
            or proof['residual_billable_model_calls'] != 0 or proof['residual_tokens'] != 0):
        raise ValueError('original failed attempt is not reconciled; no further dispatch')
    with closing(sqlite3.connect((failed / 'budget.sqlite').as_uri() + '?mode=ro', uri=True)) as db:
        entries = db.execute('SELECT run,call,max_fen,actual_fen FROM calls').fetchall()
    if entries != [(old['run_id'], old['logical_call_id'], 230, 0)]:
        raise ValueError('original failed attempt ledger changed')

    registry = previous / 'run_registry.jsonl'
    rows = [json.loads(line, object_pairs_hook=unique_object) for line in registry.read_text().splitlines()]
    approval = read_json(archive / 'wave-02-002371-s1.approval.json')
    if (approval['run_root'] != str(previous) or approval['pairs'] != [['002371.SZ', 1]]
            or rows[0]['mode'] != 'course_abc'):
        raise ValueError('source batch binding changed')
    audit = CourseAudit(previous, approval, sha({'batch': rows[0]['batch_sha256'], 'approval': approval['approval_id']}),
                        existing=True)
    spend = sum(actual for _, _, _, actual in audit.budget.entries())
    billable = {path.name: digest(path.read_bytes()) for path in audit.root.glob('*.receipt.json')
                if '--insight.jev_verify.' not in path.name}
    if (not billable or billable != proof['wave_02_receipt_sha256']
            or spend != proof['local_wave_02']['guarded_reference_fen']):
        raise ValueError('confirmed prior usage does not match the source batch receipts')

    done = {row['task']: row for row in rows[1:]}
    keys = [f'002371.SZ/s1/{kind}' for kind in ('freeze', 'A', 'B', 'C')]
    if set(done) != set(keys) or any(row['status'] != 'completed' for row in done.values()):
        raise ValueError('source batch has incomplete or unexpected tasks')
    freeze, a_run, b_run, c_run = (done[k] for k in keys)
    store = RunStore(previous / 'runs')
    parent = freeze['run_id']
    fork = load_frozen_fork(store, parent, condition='B', seed=1)
    initial_hash = _verify(store, parent, 'freeze', None)['initial_sha256']
    for arm, row in zip(('A', 'B', 'C'), (a_run, b_run, c_run), strict=True):
        if (row['parent_run_id'] != parent or row['initial_sha256'] != initial_hash
                or any(row.get(key) != value for key, value in _verify(
                    store, row['run_id'], arm, load_frozen_fork(store, parent, condition=arm, seed=1)).items())):
            raise ValueError('archived comparison reports are no longer tied to the shared freeze')
    return {'run_root': str(archive / 'wave-03-002371-s1-b-repair'), 'condition': 'B', 'ticker': '002371.SZ',
            'seed': 1, 'frozen_parent_run_id': parent, 'initial_sha256': initial_hash,
            'preserved_runs': {'A': a_run['run_id'], 'B_original': b_run['run_id'], 'C': c_run['run_id']},
            'reconciliation_sha256': digest(reconciliation.read_bytes()), 'source_registry_sha256': digest(registry.read_bytes()),
            'previous_reference_fen': spend, 'max_attempt_fen': 400}, fork


def _load_capture(archive, manifest, ticker, run_id):
    path = archive / ticker / 'captured.json'
    raw = path.read_bytes()
    if digest(raw) != manifest['evidence_sha256'][ticker]['capture_sha256']:
        raise ValueError('archive changed since admission')
    saved = json.loads(raw, object_pairs_hook=unique_object)
    src = saved['draft']
    if (src['ticker'], src['cutoff']) != (ticker, manifest['cutoff_date']):
        raise ValueError('archived ticker or date differs from the manifest')
    bound = {**src, 'run_id': run_id, 'evidence': [{**item, 'run_id': run_id} for item in src['evidence']]}
    draft, record = project_market_capture({**saved, 'draft': bound})
    return draft.capabilities, record, saved['context']


def run_batch(root, manifest, approval, archive, *, bailian_key, decisions_key, bailian_http, router_http, progress=None):
    """Run only authorized pairs with explicit guarded HTTP transports, or a mock client in tests."""
    root = root.resolve()
    pairs = approved_pairs(manifest, approval, root)
    recovery_fork = None
    if 'b_recovery' in manifest:
        binding, recovery_fork = first_b_recovery(archive)
        if manifest['b_recovery'] != binding or manifest['decisions'] is not None or decisions_key or router_http is not None:
            raise ValueError('B recovery must preserve its exact lineage and use no Decisions transport')
    if not bailian_key or (recovery_fork is None and (not decisions_key or router_http is None)):
        raise ValueError('required credentials or transport are not explicitly supplied')
    if manifest.get('course_author_reply_repair') != COURSE_AUTHOR_REPLY_REPAIR:
        raise ValueError('manifest does not bind the current course author reply policy')
    config = {'course_archived_evidence_only': True, 'evidence_search_enabled': False,
              'course_author_reply_repair': manifest['course_author_reply_repair'],
              'llm_provider': 'bailian', 'backend_url': ENDPOINT, 'quick_think_llm': MODEL, 'deep_think_llm': MODEL,
              'llm_max_retries': 0, 'evidence_timeout_seconds': 900, 'insight_review_policy': 'targeted-v1'}
    requests = {(ticker, seed): AnalysisRequest(ticker, manifest['cutoff_date'], effective_config=config)
                for ticker, seed in pairs}
    audit = None

    def setup(fingerprint, rows):
        nonlocal audit
        audit = CourseAudit(root, approval, sha({'batch': fingerprint, 'approval': approval['approval_id']}), existing=bool(rows))
        return audit.verify

    def decisions_request(run_id, logical, *, dispatch, **options):
        if recovery_fork is not None:
            raise ModelMeterStop('B recovery cannot dispatch Decisions')

        def before_send():
            audit.begin(run_id, logical, reserve_fen=0, route='openrouter', model=COURSE_MODEL)
            dispatch()

        def save_receipt(receipt):
            cost = receipt.get('cost')
            zero = receipt.get('http_status') == 200 and type(cost) in (int, float) and cost == 0
            audit.finish(run_id, logical, receipt=receipt, actual_fen=0 if zero else None)

        return guarded_course_decision(**options, api_key=decisions_key, client=router_http,
                                       before_send=before_send, save_receipt=save_receipt)

    class ClosedCaller(InsightModelCaller):
        def __call__(self, *args, **kwargs):
            try:
                return super().__call__(*args, **kwargs)
            except InsightUnavailable as exc:
                if str(exc) in {'response_unknown', 'budget_exhausted'}:
                    raise ModelMeterStop(str(exc)) from None
                raise

    class ArchiveSources:
        def __init__(self, request, run_id, *_args):
            self.ticker, self.run_id = request.ticker, run_id

        def collect(self):
            self.source_admission, record, context = _load_capture(archive, manifest, self.ticker, self.run_id)
            return record, context

    def deny_search():
        raise AssertionError('course batch cannot construct a search transport')

    def make_runner(observer):
        return NativeRunner(observer, sources_factory=ArchiveSources, search_session_factory=deny_search,
                            caller_factory=lambda **kw: ClosedCaller(**kw,
                                request_meter=partial(guarded_bailian_request, audit, bailian_key, bailian_http),
                                course_decision_request=decisions_request))

    full = recovery_fork is None
    return _rehearse(root, requests, make_runner, progress, include_c=full, course_jev_study=full,
                     rehearsal_inputs={'manifest': manifest, 'approval': approval}, setup=setup,
                     recovery_fork=recovery_fork)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--draft', required=True, type=Path)
    parser.add_argument('--archive', required=True, type=Path)
    parser.add_argument('--cutoff', required=True)
    parser.add_argument('--recover-first-b', action='store_true', help='Original 002371.SZ seed 1 freeze; B only')
    parser.add_argument('--prepared-manifest', type=Path, help='Exact previously prepared manifest; required for dispatch')
    operation = parser.add_mutually_exclusive_group()
    operation.add_argument('--approval', type=Path, help='Separate, exact per-wave approval; omit to plan only')
    operation.add_argument('--check-offer', action='store_true', help='Fetch only public OpenRouter pricing; no model calls')
    operation.add_argument('--check-bailian-direct', action='store_true', help='No-key test of Bailian direct HTTPS; no model calls')
    parser.add_argument('--credentials-file', type=Path, help='Explicit local dotenv file; never archived')
    args = parser.parse_args()
    try:
        manifest = prepare_manifest(read_json(args.draft), args.archive, args.cutoff,
                                    recover_first_b=args.recover_first_b)
        if args.check_offer or args.check_bailian_direct:
            if args.recover_first_b and args.check_offer:
                raise ValueError('B-only recovery has no Decisions offer')
            if args.credentials_file is not None:
                raise ValueError('public checks do not accept credentials')
            if args.check_bailian_direct:
                with bailian_client() as (client, backend):
                    result = verify_bailian_direct(client, backend)
            else:
                with openrouter_client() as client:
                    result = {**verify_free_offer(client, manifest), 'transport': ROUTER_TRANSPORT}
            print(json.dumps(result, ensure_ascii=False))
            return
        if args.approval is None:
            print(json.dumps(manifest, ensure_ascii=False, indent=2))
            return
        if args.prepared_manifest is None or read_json(args.prepared_manifest) != manifest:
            raise ValueError('a matching prepared manifest is required for dispatch')
        approval = read_json(args.approval)
        root = Path(approval['run_root']).resolve()
        if root == CODE_ROOT or root.is_relative_to(CODE_ROOT):
            raise ValueError('real run artifacts must be outside the repository')
        approved_pairs(manifest, approval, root)
        if os.getenv('PYTHON_DOTENV_DISABLED') != '1':
            raise ValueError('disable ambient dotenv loading before running the course batch')
        credentials = os.environ
        if args.credentials_file is not None:
            from dotenv import dotenv_values

            credentials = dotenv_values(args.credentials_file, interpolate=False)
        bailian_key = credentials.get('BAILIAN_API_KEY')
        decisions_key = None if args.recover_first_b else credentials.get('OPENROUTER_API_KEY')
        if not bailian_key or (not args.recover_first_b and not decisions_key):
            raise ValueError('required provider credentials are absent from the approved local configuration')
        router_context = nullcontext() if args.recover_first_b else openrouter_client()
        with router_context as router_http, bailian_client() as (bailian_http, backend):
            if router_http is not None:
                verify_free_offer(router_http, manifest)
            verify_bailian_direct(bailian_http, backend)
            rows = run_batch(root, manifest, approval, args.archive, bailian_key=bailian_key, decisions_key=decisions_key,
                             bailian_http=bailian_http, router_http=router_http,
                             progress=lambda row: print(json.dumps(row, ensure_ascii=False), flush=True))
        print(json.dumps({'tasks': len(rows), 'manifest_sha256': sha(manifest)}))
    except (OfferCheckError, BailianDirectError) as exc:
        parser.exit(2, f'{exc}\n')
    except (OSError, ValueError, KeyError, TypeError, ModelMeterStop, sqlite3.Error, ResearchCheckpointConflict) as exc:
        # Do not print provider or schema data.
        parser.exit(2, f'course batch stopped ({type(exc).__name__}); inspect the local admission and receipt records\n')


if __name__ == '__main__':
    main()
