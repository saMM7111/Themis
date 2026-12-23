"""Record station taps and debit transit passes."""
from fares import fare_for_trip

TRANSFER_MINUTES = 45

def record_tap(balance: int, concession: bool, trips_today: int, minutes_since_tap: int):
    """A recent tap counts as a transfer and leaves the balance unchanged."""
    if minutes_since_tap <= TRANSFER_MINUTES:
        return {"balance": balance, "result": "transfer"}
    charge = fare_for_trip(concession, trips_today)
    if balance < charge:
        return {"balance": balance, "result": "insufficient_credit"}
    return {"balance": balance - charge, "result": "accepted"}
