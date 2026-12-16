"""Synthetic support queue used for evidence-backed retrieval evaluations."""

URGENT_CUSTOMER_TIERS = {"critical", "enterprise"}


def response_window_hours(tier: str, outage: bool) -> int:
    if outage and tier in URGENT_CUSTOMER_TIERS:
        return 1
    return 24


def can_auto_close(resolved_days: int, has_owner: bool) -> bool:
    return resolved_days >= 7 and has_owner
