"""Create a downstream-only run input from a committed, read-only parent."""

from __future__ import annotations

from dataclasses import dataclass

from tradingagents.agents.schemas._insight import FrozenInitialInsights
from tradingagents.agents.schemas._verification_plan import canonical_sha256
from tradingagents.execution.native_runner import WORKFLOW_VERSION
from tradingagents.runtime.research_checkpoint import ResearchCheckpointConflict, load_checkpoint
from tradingagents.runtime.run_models import utc_timestamp

# Only these controls can differ between a parent and its downstream runs.
_REVIEW_FIELDS = {"challenge_enabled", "jev_verification_enabled", "jev_model", "jev_fallback_model",
                  "jev_study_profile_sha256", "jev_threshold_clear", "jev_threshold_risk", "jev_candidate_limit",
                  "stop_after_initial_insights", "course_author_reply_repair"}


def _upstream_config(identity):
    values = {key: value for key, value in identity["config"].items() if key not in _REVIEW_FIELDS}
    if "stage_models" in values:
        values["stage_models"] = {k: v for k, v in values["stage_models"].items() if k != "challenge"}
        if not values["stage_models"]:
            del values["stage_models"]
    return values


@dataclass(frozen=True)
class FrozenFork:
    parent_run_id: str
    condition: str
    seed: int
    initial: FrozenInitialInsights
    parent_identity: dict

    def prepare(self, journal, request):
        state = journal.state
        initial = self.initial
        if state["run_id"] == self.parent_run_id:
            raise ResearchCheckpointConflict("a fork requires a different run ID")
        if (initial.ticker, initial.analysis_date.isoformat(), initial.focus_question) != (
                request.ticker, request.analysis_date, request.research_question):
            raise ResearchCheckpointConflict("experiment fork input identity changed")
        if (_upstream_config(self.parent_identity) != _upstream_config(state["identity"])
                or self.parent_identity.get('course_archived_evidence_only')
                != state['identity'].get('course_archived_evidence_only')):
            raise ResearchCheckpointConflict("experiment fork changed a shared configuration field")
        identity = state["identity"]
        expected = (self.condition != "A", self.condition in {"C", "K"})
        if expected != (identity.get("challenge_enabled", True), identity["jev_verification_enabled"]):
            raise ResearchCheckpointConflict("experiment fork condition does not match request")
        frozen = initial.model_dump(mode="json")
        lineage = {"parent_run_id": self.parent_run_id, "condition": self.condition,
                   "seed": self.seed, "initial_sha256": canonical_sha256(frozen)}
        saved = state.get("experiment_lineage")
        if saved is not None:
            if any(saved.get(key) != value for key, value in lineage.items()):
                raise ResearchCheckpointConflict("experiment fork lineage changed")
        else:
            if state["records"] or "native_seed" in state or "insight.report" in state:
                raise ResearchCheckpointConflict("will not seed an existing research run")
            journal.put("experiment_lineage", {**lineage, "forked_at": utc_timestamp()})
        if "insight.initial_frozen" not in state:
            journal.put("insight.initial_frozen", frozen)
        if "insight.review_catalog" not in state:
            journal.put("insight.review_catalog", frozen["merged"])
        return initial


def load_frozen_fork(parent_store, parent_run_id, *, condition, seed):
    if condition not in {"A", "B", "C", "K"} or type(seed) is not int or seed not in {1, 2}:
        raise ValueError("invalid experiment condition or seed")
    state = load_checkpoint(parent_store, parent_run_id)
    if (state is None or "insight.initial_frozen" not in state or "experiment_lineage" in state
            or state["identity"].get("workflow_version") != WORKFLOW_VERSION
            or state["identity"]["config"].get("stop_after_initial_insights") is not True):
        raise ResearchCheckpointConflict("parent has no committed initial-insight freeze")
    initial = FrozenInitialInsights.model_validate(state["insight.initial_frozen"])
    return FrozenFork(parent_run_id, condition, seed, initial, state["identity"])
