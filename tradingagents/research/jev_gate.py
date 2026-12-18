"""Selective review policy. Only reviewed, held-out-qualified snapshots belong here."""
import json
from dataclasses import asdict, dataclass
from hashlib import sha256


@dataclass(frozen=True)
class Qualification:
    snapshot: str
    provider: str
    context: str
    candidate_limit: int
    protocol: str
    support_min: float
    conflict_max: float  # exclusive: equality is a conflict
    validation_record: str  # versioned independent labels, company split and acceptance report

    def __post_init__(self):
        if not all((self.snapshot, self.provider, self.context, self.validation_record, self.protocol)):
            raise ValueError('incomplete Jev qualification')
        if not (1 <= self.candidate_limit <= 126 and 0 <= self.support_min <= 1 and 0 < self.conflict_max <= 1):
            raise ValueError('invalid Jev qualification limits')


PROTOCOL = 'jev-questions-and-evidence-v1'
# No independent acceptance set yet. A model name or a CLI score override is not a qualification.
QUALIFIED: tuple[Qualification, ...] = ()

COURSE_STUDY_VERSION = 'course-study-v1'
COURSE_MODEL = 'perplexity/pplx-decider-flash-v1.3:free'
_COURSE_PROFILE = Qualification(
    snapshot='perplexity/pplx-decider-flash-v1.3-20261112', provider='Perplexity',
    context='insight-handoff-v3', candidate_limit=126, protocol=PROTOCOL,
    support_min=0.85, conflict_max=0.12,
    validation_record='2026-12-01-catl-wallex-development-replay',
)


def course_study_gate(context, config):
    """Freeze the approved research profile without adding production qualification."""
    if (context != _COURSE_PROFILE.context or config.get('jev_model') != COURSE_MODEL
            or 'jev_fallback_model' not in config or config['jev_fallback_model'] is not None
            or config.get('jev_candidate_limit') != _COURSE_PROFILE.candidate_limit
            or config.get('challenge_enabled', True) is not True
            or config.get('jev_verification_enabled') is not True
            or config.get('jev_study_profile_sha256') is not None):
        raise ValueError('request is incompatible with the fixed course Jev profile')
    profile = asdict(_COURSE_PROFILE)
    return {'version': COURSE_STUDY_VERSION, 'protocol': PROTOCOL,
            'profiles': [profile], 'study_digest': profile_digest(profile)}


def profile_digest(profile):
    return sha256(json.dumps(profile, sort_keys=True, separators=(',', ':'), allow_nan=False).encode()).hexdigest()


def freeze_gate(context, limit, study_digest=None):
    profiles = [asdict(p) for p in QUALIFIED if (p.context, p.candidate_limit, p.protocol) == (context, limit, PROTOCOL)]
    if study_digest is not None:
        profiles = [p for p in profiles if profile_digest(p) == study_digest]
        if len(profiles) != 1:
            raise ValueError('study requires an exact qualified Jev profile digest')
    if len({(p['snapshot'], p['provider']) for p in profiles}) != len(profiles):
        raise ValueError('ambiguous Jev qualification')
    return {'version': 'qualified-v1', 'protocol': PROTOCOL, 'profiles': profiles, 'study_digest': study_digest}


def evaluate(gate, meta, scores, questions, *, cited_covered):
    """Return actual routing and its audit reason. Never borrow the primary model's profile."""
    profile = next((p for p in gate['profiles'] if (p['snapshot'], p['provider']) ==
                    (meta.get('model'), meta.get('provider'))), None)
    if profile is None:
        return 'jev_uncertain', (), 'unqualified_snapshot'
    if not cited_covered or not questions.keys() <= scores.keys():
        return 'jev_uncertain', (), 'incomplete_evidence'
    conflicts = tuple(k[9:] for k in questions if k.startswith('conflict_') and scores[k] >= profile['conflict_max'])
    if conflicts:
        return 'jev_high_risk', conflicts, 'qualified_conflict'
    if min(scores['evidence_sufficient'], scores['reasoning_sound']) >= profile['support_min']:
        return 'jev_clear', (), 'qualified_support'
    return 'jev_uncertain', (), 'insufficient_support'
