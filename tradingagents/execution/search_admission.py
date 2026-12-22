"""Persist admission once so crash replay preserves captured source bytes."""

from tradingagents.agents.schemas._search import AdmissionBatchV1
from tradingagents.observability.canonical import canonical_sha256
from tradingagents.research.search_admission import admit_search_batch
from tradingagents.research.search_recovery import recover_fields
from tradingagents.runtime.research_checkpoint import ResearchCheckpointConflict


def admit_saved_search(batch, *, ticker, cutoff, requirements, ledger, excerpt_policy=None):
    identity = canonical_sha256({'batch': batch, 'ticker': ticker, 'cutoff': str(cutoff), 'requirements': requirements})
    key = 'search.admission.'+batch.batch_id
    cached = ledger.cached_result(key)
    if cached is not None:
        if cached['input'] != identity:
            raise ResearchCheckpointConflict('search admission input changed')
        return AdmissionBatchV1.model_validate(cached['admitted'])
    # The run's frozen web_excerpt_policy fixes the policy, so it stays out of the cached input identity.
    admitted = recover_fields(admit_search_batch(batch, ticker=ticker, cutoff=cutoff, excerpt_policy=excerpt_policy),
                              requirements=requirements)
    ledger.record_result(key, {'input': identity, 'admitted': admitted.model_dump(mode='json')})
    return admitted
