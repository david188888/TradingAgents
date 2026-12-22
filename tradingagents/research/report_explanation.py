"""Current Insight explanation targets and validation."""
import hashlib
import json

from tradingagents.agents.schemas._report_explanation import TARGET_POLICY


def text_hash(text):
    return hashlib.sha256(text.encode()).hexdigest()


def explanation_targets(record, *, batched=False, policy=TARGET_POLICY):
    """Select explanation targets; saved jobs must pass their own policy to keep their binding."""
    targets, excluded, size = {}, {}, 0
    items = (*record.insights, *record.focus_insights)
    if policy == TARGET_POLICY:
        # Accepted, then the user's focus, then pending; withdrawn or superseded Insights are not explained.
        items = (*(i for i in record.insights if i.status == 'accepted'),
                 *(i for i in record.focus_insights if i.status != 'excluded'),
                 *(i for i in record.insights if i.status == 'pending'))
    for item in items:
        key = 'insight:' + item.insight_id
        text = '\n'.join((item.rendered.claim, item.rendered.reasoning, item.rendered.limitations))
        target = {'target': key, 'text': text, 'text_sha256': text_hash(text),
            'references': list(item.source_ids), 'facts': [], 'research_disposition': item.status}
        length = len(json.dumps(target, ensure_ascii=False))
        if length + 2 > 32000 or not batched and (len(targets) >= 32 or size + length > 32000):
            excluded[key] = 'target_too_large' if batched else 'capacity_limited'
        else:
            targets[key] = target
            size += length
    return targets, excluded


def validate_explanation_entry(entry, target):
    from tradingagents.research.quantity_tokens import _scan_literal
    if entry.target != target["target"] or not set(entry.references) <= set(target["references"]):
        raise ValueError("reference_invalid")
    _scan_literal(entry.explanation, "explanation")
    _scan_literal(entry.uncertainty, "uncertainty")
