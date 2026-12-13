from sqlpilot_agent.sandbox.ast_checker import parse_and_check_sql
from sqlpilot_agent.sandbox.exceptions import (
    SQLSandboxError,
    SQLSecurityError,
    SQLSyntaxError,
)
from sqlpilot_agent.sandbox.rewriter import rewrite_sql


def validate_and_rewrite_sql(raw_sql: str, max_limit: int = 100, timeout_ms: int = 3000) -> str:
    return rewrite_sql(parse_and_check_sql(raw_sql), max_limit, timeout_ms)


__all__ = [
    "SQLSandboxError",
    "SQLSecurityError",
    "SQLSyntaxError",
    "validate_and_rewrite_sql",
]
