"""Errors shared by the storage modules."""


class RefusedChangeError(ValueError):
    """A change that would lose or corrupt data; the message says what to do instead."""
