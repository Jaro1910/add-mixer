from __future__ import annotations


class AppError(Exception):
    """Error with a stable code. The UI translates the code; `detail` is the raw cause."""

    def __init__(self, code: str, detail: str = "", status: int = 400, **params):
        super().__init__(detail or code)
        self.code = code
        self.detail = detail
        self.status = status
        self.params = params

    def to_dict(self) -> dict:
        return {"code": self.code, "detail": self.detail, "params": self.params}
