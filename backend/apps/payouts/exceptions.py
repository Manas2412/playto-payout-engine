class InsufficientFundsError(Exception):
    pass


class RequestInFlightError(Exception):
    pass


class ExpiredIdempotencyKeyError(Exception):
    pass
