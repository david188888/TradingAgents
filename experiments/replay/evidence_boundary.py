"""Fork a saved V9 run at its evidence boundary; supplements are disabled or served from the parent's results.

The child reuses the parent's saved, qualified evidence record and reruns the specialists and everything
after them. Nothing is ever dispatched for a specialist supplement request. With supplements ``off`` (the
default) each request becomes a typed ``replay_supplement_disabled:<kind>`` gap. With ``cached`` a request is
answered from the parent's saved supplement result with the same cache key, and any other request becomes a
typed ``replay_supplement_unavailable:<kind>`` gap. See ``README.md`` for the cache keys and their limits.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import combinations

from tradingagents.agents.schemas._evidence_record import EvidenceRecord
from tradingagents.agents.schemas._insight import CapabilityRequest, FrozenInitialInsights
from tradingagents.agents.schemas._search import AdmissionBatchV1, SearchBatchV1
from tradingagents.agents.schemas._verification_plan import canonical_sha256 as inputs_sha256
from tradingagents.execution.capability_gateway import _disclosure_terms
from tradingagents.execution.models import AnalysisRequest
from tradingagents.execution.native_runner import (
    WORKFLOW_VERSION,
    capability_supplement_policy,
    load_native_seed_from_state,
    native_identity,
)
from tradingagents.experiments.fork import PRODUCT_VARIANT_FIELDS
from tradingagents.observability.canonical import canonical_sha256
from tradingagents.research.evidence_revisions import (
    affected_roles,
    append_admission,
    recompute_revision,
)
from tradingagents.research.insight_report import parse_insight_report
from tradingagents.research.insights import build_insight_catalog
from tradingagents.research.minimum_evidence import compute_checks
from tradingagents.research.native_policy import fact_views
from tradingagents.research.native_versions import (
    EXPERIMENTAL_INSIGHT_CONTEXT_POLICY,
    INSIGHT_PROMPT_POLICY,
    REVISION_POLICY,
    SCOPED_REPAIR_POLICY,
    SPECIALIST_EVIDENCE_POLICY,
)
from tradingagents.research.record_codec import snapshot_view
from tradingagents.research.valuation import ValuationInputsV1, assess_valuation
from tradingagents.runtime.research_checkpoint import (
    ResearchCheckpointConflict,
    ResearchJournal,
    load_checkpoint,
)

# Config overlays: the downstream review controls plus the specialist hand-off format.
EVIDENCE_VARIANT_FIELDS = PRODUCT_VARIANT_FIELDS | {'insight_experiment'}
# Replay-only identity overlay for the specialist evidence view; null keeps valuation with operating_quality.
EVIDENCE_POLICY_FIELD = 'specialist_evidence_policy'
# Replay-only overlay key that shapes the child identity, not its config. Omitted keeps the current
# product default (scoped repair); null selects the legacy repair prompt kept for older checkpoints.
REPAIR_POLICY_FIELD = 'insight_repair_policy'
# Same pattern: null supersedes a role at once and leaves product replies unrepaired.
REVISION_POLICY_FIELD = 'insight_revision_policy'
# Same pattern: null keeps the prompt wording of checkpoints without the key.
PROMPT_POLICY_FIELD = 'insight_prompt_policy'
UNAVAILABLE = 'replay_supplement_unavailable:'
DISABLED = 'replay_supplement_disabled:'
SUPPLEMENT_MODES = ('off', 'cached')


def search_key(role, question):
    """The product's own gap identity for a specialist web question (``collect_insight_supplement``)."""
    return 'insight-gap.' + canonical_sha256({'role': role, 'question': question})


def capability_key(role, request):
    """Role, card and what the fetch reads: CNINFO title terms for disclosure_search, nothing else for the rest."""
    terms = _disclosure_terms(request['query']) if request['capability_id'] == 'disclosure_search' else ()
    return role, request['capability_id'], terms


def _disclosure_owner(observation, requests):
    """Which of several same-card queries in one parent batch found this announcement title, if decidable."""
    title = observation.source.content.text.split('《', 1)[-1].rsplit('》', 1)[0]
    terms = [_disclosure_terms(request['query']) for request in requests]
    owners = [r for r, t in zip(requests, terms, strict=True) if t and all(term in title for term in t)] or [
        r for r, t in zip(requests, terms, strict=True) if t and max(t, key=len) in title]
    return owners[0] if len(owners) == 1 else None


def _search_cache(results):
    cache = {}
    for key, value in results.items():
        if not key.startswith('search.batch.'):
            continue
        batch = SearchBatchV1.model_validate(value['batch'])
        saved = results.get('search.admission.' + batch.batch_id)
        requests = [r for r in batch.requests if r.kind == 'supplement' and r.gap_id]
        if saved is None or not requests:
            continue
        admitted = AdmissionBatchV1.model_validate(saved['admitted'])
        for request in requests:
            cache.setdefault(request.gap_id, {'parent': 'search.batch.' + batch.batch_id,
                                              'observations': {}, 'gaps': list(batch.stop_reasons)})
        for hit in batch.hits:
            # The product's admission links a hit to the requests whose outcomes returned it.
            tasks = {o.task_id for o in batch.outcomes if any(
                h.url.split('#')[0] == hit.url.split('#')[0] or h.canonical_url == hit.canonical_url for h in o.hits)}
            linked = [r for r in requests if r.provider == hit.provider and r.task_id in tasks]
            for observation in admitted.observations:
                if observation.source.public_url == hit.url:
                    for request in linked:
                        if request.role == observation.role:
                            cache[request.gap_id]['observations'][observation.source.evidence_id] = observation
            for reason in admitted.rejections:
                if reason.endswith(':' + hit.canonical_url):
                    for request in linked:
                        cache[request.gap_id]['gaps'].append(reason)
    return cache


def _capability_cache(state, seed):
    by_role = {}
    for key in sorted(state):
        if key.startswith('insight.capability_requests.'):
            values = by_role.setdefault(key.split('.')[2], {})
            values.update((canonical_sha256(value), value) for value in state[key])
    cache = {}
    for role, values in by_role.items():
        # Recover each saved gateway batch by recomputing its identity over the role's requests in queue order.
        for size in (1, 2):
            for requests in combinations(values.values(), size):
                identity = canonical_sha256({
                    'role': role, 'ticker': seed.ticker, 'cutoff': str(seed.analysis_date),
                    'requests': [CapabilityRequest.model_validate(r).model_dump(mode='json') for r in requests]})
                saved = state['results'].get('capability.batch.' + identity)
                if saved is None:
                    continue
                admitted = AdmissionBatchV1.model_validate(saved['admitted'])
                for card in dict.fromkeys(r['capability_id'] for r in requests):
                    failures = [g for g in saved['gaps'] if g.startswith(f'capability_unavailable:{card}:')]
                    # Requests past the card limit or the budget were never dispatched and stay uncached.
                    same = [r for r in requests if r['capability_id'] == card]
                    same = same[:saved['executed'].count(card) + len(failures)]
                    for request in same:
                        rows = [o for o in admitted.observations if o.capability == card
                                and (len(same) == 1 or _disclosure_owner(o, same) is request)]
                        gaps = [g for g in saved['gaps'] if g == f'capability_empty:{card}'] + failures
                        cache[capability_key(role, request)] = {
                            'parent': 'capability.batch.' + identity,
                            'observations': {o.source.evidence_id: o for o in rows}, 'gaps': gaps}
    return cache


@dataclass(frozen=True)
class EvidenceFork:
    parent_run_id: str
    parent_identity: dict
    seed_state: dict
    source_admission: list
    search: dict
    capability: dict
    parent_accepted: tuple
    evidence_roles: tuple

    def cached_roles(self):
        return {o.role for entry in (*self.search.values(), *self.capability.values())
                for o in entry['observations'].values()}

    def cached_entries(self):
        return sum(1 for entry in (*self.search.values(), *self.capability.values()) if entry['observations'])


def load_evidence_fork(parent_store, parent_run_id):
    state = load_checkpoint(parent_store, parent_run_id)
    if (state is None or 'native_seed' not in state or state['identity'].get('workflow_version') != WORKFLOW_VERSION
            or state['identity'].get('course_archived_evidence_only')):
        raise ResearchCheckpointConflict('parent has no saved product evidence record')
    if state.get('insight.report') is not None:
        insights = parse_insight_report(state['insight.report']).insights
    elif 'insight.initial_frozen' in state:
        insights = FrozenInitialInsights.model_validate(state['insight.initial_frozen']).insights
    else:
        raise ResearchCheckpointConflict('parent has no completed specialist research')
    seed = load_native_seed_from_state(state)
    roles = tuple(role for role, facts in fact_views(seed, valuation=True).items()
                  if build_insight_catalog(seed, facts=facts).evidence)
    return EvidenceFork(parent_run_id, state['identity'], state['native_seed'], state.get('native_source_admission', []),
                        _search_cache(state['results']), _capability_cache(state, seed),
                        tuple(i for i in insights if i.status == 'accepted'), roles)


def child_request(fork, overlay):
    """The parent's request with the variant overlay; returns the child's identity as the product freezes it."""
    if not set(overlay) <= EVIDENCE_VARIANT_FIELDS | {REPAIR_POLICY_FIELD, EVIDENCE_POLICY_FIELD, REVISION_POLICY_FIELD,
                                                    PROMPT_POLICY_FIELD}:
        raise ValueError('invalid replay variant, overlay field or repeat')
    overlay = dict(overlay)
    repair = overlay.pop(REPAIR_POLICY_FIELD, SCOPED_REPAIR_POLICY)
    if repair not in (None, SCOPED_REPAIR_POLICY):
        raise ValueError(f'insight_repair_policy must be null or {SCOPED_REPAIR_POLICY}')
    revision = overlay.pop(REVISION_POLICY_FIELD, REVISION_POLICY)
    if revision not in (None, REVISION_POLICY):
        raise ValueError(f'insight_revision_policy must be null or {REVISION_POLICY}')
    prompt = overlay.pop(PROMPT_POLICY_FIELD, INSIGHT_PROMPT_POLICY)
    if prompt not in (None, INSIGHT_PROMPT_POLICY):
        raise ValueError(f'insight_prompt_policy must be null or {INSIGHT_PROMPT_POLICY}')
    evidence_policy = overlay.pop(EVIDENCE_POLICY_FIELD, SPECIALIST_EVIDENCE_POLICY)
    if evidence_policy not in (None, SPECIALIST_EVIDENCE_POLICY):
        raise ValueError(f'specialist_evidence_policy must be null or {SPECIALIST_EVIDENCE_POLICY}')
    identity = fork.parent_identity
    config = {**identity['config'], **overlay}
    config.pop('stop_after_initial_insights', None)
    if config.get('insight_experiment') is None:
        config.pop('insight_experiment', None)
    request = AnalysisRequest(identity['ticker'], identity['cutoff'], effective_config=config,
                              research_question=identity['research_question'])
    child = native_identity(request)
    if repair is None:
        # The resume contract keeps a checkpoint without this key on the original repair prompt.
        child.pop('insight_repair_policy')
    if revision is None:
        child.pop(REVISION_POLICY_FIELD)
    if prompt is None:
        child.pop(PROMPT_POLICY_FIELD)
    if evidence_policy is None:
        child.pop(EVIDENCE_POLICY_FIELD)
        child['capability_supplement_policy'] = capability_supplement_policy(market_valuation=False)
    return request, child


def identity_drift(parent, child):
    """Identity fields where the child differs from the parent; current code may have moved since it ran."""
    keys = sorted(key for key in parent.keys() | child.keys() if key != 'config' and parent.get(key) != child.get(key))
    config = sorted(key for key in parent['config'].keys() | child['config'].keys()
                    if parent['config'].get(key) != child['config'].get(key))
    return keys + [f'config.{key}' for key in config]


def _rebased(value, parent, child):
    if isinstance(value, dict):
        return {k: child if k == 'run_id' and v == parent else _rebased(v, parent, child) for k, v in value.items()}
    if isinstance(value, list):
        return [_rebased(item, parent, child) for item in value]
    return value


def child_seed(seed_state, parent_run_id, child_run_id):
    """The parent's evidence record under the child's run ID; derived valuation and checks hash the run ID."""
    value = _rebased(seed_state, parent_run_id, child_run_id)
    if value.get('valuation') is not None:
        inputs = ValuationInputsV1.model_validate(value['valuation']['inputs'])
        value['valuation'] = {**value['valuation'], 'input_sha256': inputs_sha256(inputs),
                              'assessment': assess_valuation(inputs).model_dump(mode='json')}
    if value.get('evidence_checks') is not None:
        bare = EvidenceRecord.model_validate({**value, 'evidence_checks': None, 'check_revisions': []})
        value = {**value, 'evidence_checks': compute_checks(bare).model_dump(mode='json'),
                 'check_revisions': [compute_checks(snapshot_view(bare, item['input_snapshot_id'])).model_dump(mode='json')
                                     for item in value['check_revisions']]}
    return EvidenceRecord.model_validate(value).model_dump(mode='json')


def seed_child(observer, fork, identity):
    """Write the child checkpoint with the parent's evidence record, so the runner resumes after collection."""
    journal = ResearchJournal(observer, identity)
    journal.put('native_seed', child_seed(fork.seed_state, fork.parent_run_id, observer.run_id))
    journal.put('native_source_admission', fork.source_admission)


@dataclass
class SupplementReplay:
    """Drop-in for the runner's two supplement collectors; the ``log`` lists every hit and gap."""
    fork: EvidenceFork
    mode: str = 'off'
    log: list = field(default_factory=list)

    def _serve(self, kind, round_id, role, query, key, entry, observations, gaps):
        self.log.append({'kind': kind, 'round': round_id, 'role': role, 'query': query, 'hit': entry is not None,
                         **({'parent': entry['parent'], 'observations': len(entry['observations'])} if entry else {})})
        if entry is None:
            gaps.append((DISABLED if self.mode == 'off' else UNAVAILABLE) + key)
            return
        observations.update(entry['observations'])
        gaps.extend(entry['gaps'])

    def _admit(self, record, observations, gaps, *, ledger, kind, round_id, revise):
        current = record
        if observations:
            batch = AdmissionBatchV1(batch_id=f'replay.{kind}.{round_id}', observations=tuple(observations.values()))
            current = append_admission(record, batch, round_id=f'replay.{kind}.{round_id}')
            if revise:
                current = recompute_revision(current, journal=ledger.journal)
        ledger.record_result(f'replay.{kind}.round.{round_id}',
                             {'requests': [item for item in self.log if item['kind'] == kind
                                           and item['round'] == round_id]})
        return current, {'catalogs': {role: build_insight_catalog(current, facts=facts)
                                      for role, facts in fact_views(current, valuation=True,
                                                                    market_valuation=self.market_valuation).items()},
                         'affected_roles': list(affected_roles(record, current)), 'gaps': list(dict.fromkeys(gaps))}

    def search(self, record, questions, *, coordinator, ledger, round_id, excerpt_policy=None,
               market_valuation=False):
        self.market_valuation = market_valuation  # the child's frozen specialist evidence view
        # Cached observations were admitted under the parent's own excerpt policy; nothing is re-admitted.
        observations, gaps = {}, []
        for role, values in questions.items():
            for question in values:
                self._serve('web_search', round_id, role, question, 'web_search',
                            self.fork.search.get(search_key(role, question)) if self.mode == 'cached' else None,
                            observations, gaps)
        return self._admit(record, observations, gaps, ledger=ledger, kind='web_search', round_id=round_id, revise=True)

    def capability(self, record, requests, *, ledger, ensure_active, round_id, session=None,
                   available_requirements=frozenset(), market_valuation=False):
        self.market_valuation = market_valuation
        observations, gaps = {}, []
        for role, values in requests.items():
            for value in values:
                self._serve('capability', round_id, role, value, value['capability_id'],
                            self.fork.capability.get(capability_key(role, value)) if self.mode == 'cached' else None,
                            observations, gaps)
        return self._admit(record, observations, gaps, ledger=ledger, kind='capability', round_id=round_id,
                           revise=False)


def planned_upstream_calls(fork, identity, supplements):
    """Specialist, repair and supplement-review calls as (min, max); a review needs a cached delta."""
    roles = len(fork.evidence_roles)
    rounds = 2 if identity['insight_context_policy'] == EXPERIMENTAL_INSIGHT_CONTEXT_POLICY else 3
    reviewed = len(fork.cached_roles() & set(fork.evidence_roles)) if supplements == 'cached' else 0
    return {'initial_research': (roles, roles), 'repair': (0, roles),
            'supplement_review': (0, min(rounds, fork.cached_entries()) * reviewed)}
