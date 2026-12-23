"""Track library loans and renewals."""

def due_days(reference: bool, policy: dict) -> int:
    rule = "reference_days" if reference else "usual_days"
    return policy["lending"][rule]

def may_renew(renewals: int, hold_exists: bool, policy: dict) -> bool:
    if hold_exists:
        return False
    return renewals < policy["lending"]["renewal_limit"]

def overdue(days_out: int, elapsed_limit: int) -> bool:
    return days_out > elapsed_limit
