class SQLSandboxError(Exception):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(f"[{code}]{message}")


class SQLSyntaxError(SQLSandboxError):
    pass


class SQLSecurityError(SQLSandboxError):
    pass
