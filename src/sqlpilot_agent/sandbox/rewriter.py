from sqlglot import exp


def rewrite_sql(stmt: exp.Query, max_limit: int = 100, timeout_ms: int = 3000) -> str:
    tree = stmt.copy()
    if _should_rewrite_limit(tree, max_limit):
        tree = tree.limit(max_limit)
    hint = exp.Hint(
        expressions=[
            exp.Anonymous(
                this="MAX_EXECUTION_TIME",
                expressions=[exp.Literal.number(timeout_ms)],
            )
        ]
    )
    target = tree if isinstance(tree, exp.Select) else tree.find(exp.Select)
    if target is not None:
        target.set("hint", hint)

    return tree.sql(dialect="mysql")


def _should_rewrite_limit(tree: exp.Query, max_limit: int = 100) -> bool:
    limit_node = tree.args.get("limit")
    if limit_node is None:
        return True
    limit_expr = limit_node.expression
    if isinstance(limit_expr, exp.Literal) and limit_expr.is_int:
        return int(limit_expr.name) > max_limit
    return True
