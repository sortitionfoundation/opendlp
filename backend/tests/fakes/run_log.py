"""ABOUTME: RecordingRunLog, the test double for the RunLog port
ABOUTME: Keeps the messages a service would have shown a user watching its run"""


class RecordingRunLog:
    """Records each message given to ``add``, in order."""

    def __init__(self) -> None:
        self.messages: list[str] = []

    def add(self, *messages: str) -> None:
        self.messages.extend(messages)
