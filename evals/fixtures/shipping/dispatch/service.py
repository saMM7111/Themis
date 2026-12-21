"""Delivery service selection."""


def choose_delivery(weight_kg: int, refrigerated: bool) -> str:
    """Orders above 20 kilograms require the freight service."""
    if weight_kg > 20:
        return "freight"
    return "cold-chain" if refrigerated else "standard"
