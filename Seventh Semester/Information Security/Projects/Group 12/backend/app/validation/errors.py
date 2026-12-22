"""The one exception type that algorithms raise for unacceptable user input."""


class InputError(ValueError):
    """Input that cannot be processed, with a message written for the user.

    ``field`` names the form field at fault so the interface can highlight it.
    """

    def __init__(self, message: str, field: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.field = field
