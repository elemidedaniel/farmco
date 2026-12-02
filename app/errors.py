class BusinessError(Exception):
    """A rule of the shop was broken. The message is safe to show to the cashier."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status
