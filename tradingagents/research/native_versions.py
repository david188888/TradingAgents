"""Frozen current research workflow and source policy identities."""

COMPANY_RESEARCH_POLICY = "timestamped-quote-cautious-judgement-v1"

REPORT_DELIVERY_POLICY = "company-basics-local-gaps-delivery-v1"

STRUCTURED_FINANCIAL_POLICY = "structured-financial-checks-v1"

FINANCIAL_DETAIL_POLICY = "financial-detail-fields-v1"

# New runs strip page residue from saved web excerpts; runs saved without it keep raw excerpts.
# v2 also accepts quoted link titles, drops share-toolbar lines and keeps only link text;
# v3 also strips HTML comments/entities, heading markers, empty table rows, plain-text menus,
# multi-line and listed links, and junk lines before the first meaningful line;
# runs frozen with v1 or v2 resume with their own cleaning.
WEB_EXCERPT_POLICY_V1 = "web-residue-cleaning-v1"
WEB_EXCERPT_POLICY_V2 = "web-residue-cleaning-v2"
WEB_EXCERPT_POLICY = "web-residue-cleaning-v3"
# Admits annual/half-year segment revenue, cost and gross-margin rows
# (cninfo.operating_detail) from the selected periodic report.
OPERATING_SEGMENT_POLICY = "operating-segment-rows-v1"
# Valuation snapshot/history, institution forecasts and peer valuation facts (with their numeric
# anchors and the valuation earnings base) go to market_context, and the valuation capability
# cards become market-only. Runs frozen without it keep valuation in operating_quality.
SPECIALIST_EVIDENCE_POLICY = "valuation-to-market-v1"

INSIGHT_WORKFLOW_VERSION = 'evidence-production-v9'

INSIGHT_POLICY = 'insight-first-v1'
COURSE_AUTHOR_REPLY_REPAIR = 'one-per-role-v1'

LEGACY_INSIGHT_CONTEXT_POLICY = 'insight-handoff-v1'
SLIM_INSIGHT_CONTEXT_POLICY = 'insight-handoff-v2'
INSIGHT_CONTEXT_POLICY = 'insight-handoff-v3'
EXPERIMENTAL_INSIGHT_CONTEXT_POLICY = 'insight-handoff-v4'
# Specialist repair of reference/number defects sees only the cited and related evidence.
SCOPED_REPAIR_POLICY = 'scoped-repair-v1'
# A regenerated specialist set replaces the effective one only when it keeps at least as many accepted
# Insights, and a reply with a citation/number defect gets one repair. Runs without it supersede at once.
REVISION_POLICY = 'retain-accepted-repair-v1'
# Synthesis drops unknown citations when a valid [I] citation remains. Runs without it fail the stage instead.
SYNTHESIS_REFERENCE_POLICY = 'drop-unknown-v1'
# Prompts state the same quantity and citation rules the host validates. Runs without it keep the old wording.
INSIGHT_PROMPT_POLICY = 'validator-aligned-prompts-v1'
INSIGHT_EXPERIMENT_FORMATS = ('compact', 'columnar')
ECONOMICAL_INSIGHT_CONTEXT_POLICIES = frozenset({INSIGHT_CONTEXT_POLICY, EXPERIMENTAL_INSIGHT_CONTEXT_POLICY})
SLIM_INSIGHT_CONTEXT_POLICIES = ECONOMICAL_INSIGHT_CONTEXT_POLICIES | {SLIM_INSIGHT_CONTEXT_POLICY}

SEARCH_RESEARCH_POLICY = {
    'version': 'dual-search-research-v1',
    'enabled': True,
    'endpoints': {'deepseek_search': 'https://api.deepseek.com/v1/tools/search',
        'deepseek_fetch': 'https://api.deepseek.com/v1/tools/fetch',
        'tavily_search': 'https://api.tavily.com/search', 'tavily_extract': 'https://api.tavily.com/extract'},
    'query_policy': 'identity-cutoff-preserving-v1', 'initial_topics': ['news', 'industry_policy', 'competitors'],
    'queries_per_gap_per_provider': 2, 'gaps_per_round': 3, 'count': 8,
    'deepseek_query_limit': 128, 'tavily_query_limit': 400, 'tavily_depth': 'basic',
    'source_admission': 'saved-original-cutoff-v1', 'field_recovery': 'exact-original-field-v1',
    'calculation': 'recovered-field-arithmetic-v1', 'record': 'evidence-record-v1',
}
