import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from sqlpilot_agent.sandbox.exceptions import SQLSecurityError, SQLSyntaxError

BANNED_FUNCTIONS: set[str] = {
    "SLEEP",
    "BENCHMARK",
    "LOAD_FILE",
    "GET_LOCK",
    "RELEASE_LOCK",
    "IS_FREE_LOCK",
}


def parse_and_check_sql(raw_sql: str) -> exp.Query:
    if not raw_sql.strip():
        raise SQLSyntaxError("EMPTY_SQL", "SQL不能为空")
    try:
        statements = sqlglot.parse(raw_sql, read="mysql")
    except ParseError as err:
        raise SQLSyntaxError("SYNTAX_ERROR", f"SQL语法解析失败{err}") from err
    valid_stmts = [stmts for stmts in statements if stmts is not None]
    if len(valid_stmts) == 0:
        raise SQLSyntaxError("EMPTY_SQL", "未解析到有效语句")
    if len(valid_stmts) > 1:
        raise SQLSecurityError("MULTI_STATEMENT", "禁止执行多条语句")
    stmt = valid_stmts[0]
    if not isinstance(stmt, (exp.Select, exp.Union)):
        raise SQLSecurityError("DISALLOWED_STATEMENT", "仅允许执行SELECT查询语句")
    if stmt.find(exp.Into, exp.Lock):
        raise SQLSecurityError("FORBIDDEN_CLAUSE", "禁止使用INTO 导出或加锁操作")
    for func in stmt.find_all(exp.Func):
        func_name = (func.name if isinstance(func, exp.Anonymous) else func.sql_name()).upper()
        if func_name in BANNED_FUNCTIONS:
            raise SQLSecurityError("BANNED_FUNCTION", f"禁止调用危险函数:{func_name}")
    return stmt
