"""Packing rules for warehouse orders."""

from dispatch.service import choose_delivery


def plan_dispatch(weight_kg: int, refrigerated: bool) -> dict:
    """Choose packaging and a delivery service for an order."""
    package = "insulated box" if refrigerated else "reusable tote"
    service = choose_delivery(weight_kg, refrigerated)
    return {"package": package, "service": service}
