"""ABOUTME: The RunLog port: the messages a running task shows the user while it runs
ABOUTME: Each message is visible at once, without waiting for the caller's transaction to commit"""

from typing import Protocol


class RunLog(Protocol):
    """Messages a running task shows the user while it runs.

    A selection runs for minutes and the progress dialog polls its record, so
    each call is written straight away, in a transaction of its own: it does
    not wait for the caller's. Only messages go this way. A run's outcome -
    its status, its result, the respondents it selected - goes through the
    caller's UnitOfWork.
    """

    def add(self, *messages: str) -> None: ...
