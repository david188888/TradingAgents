"""Fixed Jev profile of the CUHK-Shenzhen NLP 2026 course study (condition C).

This is a frozen research profile, not a production qualification: it never enters
``tradingagents.research.jev_gate.QUALIFIED``.
"""
from dataclasses import asdict

from tradingagents.research.jev_gate import PROTOCOL, Qualification, profile_digest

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
