"""Fare tables for the city transit pass."""
BASE_FARE = 240
CONCESSION_FARE = 120
DAILY_CAP = 720

def fare_for_trip(concession: bool, trips_today: int) -> int:
    """Calculate the remaining charge in cents."""
    normal = CONCESSION_FARE if concession else BASE_FARE
    already_paid = trips_today * normal
    return min(normal, max(0, DAILY_CAP - already_paid))
