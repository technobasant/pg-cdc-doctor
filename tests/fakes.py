"""A scripted stand-in for connect.Db: each handler is (substring of the SQL, rows or callable)."""

from __future__ import annotations

from typing import Any


class FakeDb:
    def __init__(self, handlers: list[tuple[str, Any]]):
        self.handlers = handlers
        self.queries: list[str] = []

    def query(self, sql: str, params: Any = None) -> list[dict[str, Any]]:
        self.queries.append(sql)
        for needle, rows in self.handlers:
            if needle in sql:
                return rows(params) if callable(rows) else rows
        raise AssertionError(f"unexpected query: {sql}")

    def one(self, sql: str, params: Any = None) -> dict[str, Any]:
        return self.query(sql, params)[0]

    def close(self) -> None:
        pass
