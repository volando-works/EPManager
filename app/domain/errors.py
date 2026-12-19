class ValidationError(ValueError):
    """A data error that can be shown to a person. May hold several messages."""

    def __init__(self, *messages: str):
        self.messages = [m for m in messages if m]
        super().__init__("; ".join(self.messages))
