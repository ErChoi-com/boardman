"""Shim for copper's ToolError."""


class ToolError(Exception):
    def __init__(self, message, code=None, fix=None, data=None, **_):
        self.code, self.fix, self.data = code, fix, data
        super().__init__(message + (f" (fix: {fix})" if fix else ""))
