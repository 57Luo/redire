class Refused(Exception):
    """A command that cannot give a positive answer.

    Exit code 1: the evidence is missing or negative. Exit code 2: wrong usage or environment.
    """

    def __init__(self, message: str, code: int = 2, **details):
        super().__init__(message)
        self.code = code
        self.details = details
