import json

from sqlpilot_agent.sandbox import SQLSandboxError, validate_and_rewrite_sql

MOCK_TABLES: dict[str, str] = {
    "users": "用户表(id ,username, created_at)",
    "posts": "帖子表(id,author_id,topic,title,like_count,created_at)",
    "comments": "评论表(id,post_id,user_id,content,created_at)",
}


def list_tables(keyword: str | None = None) -> str:
    kw = (keyword or "").strip().lower()
    if not kw:
        return json.dumps(MOCK_TABLES, ensure_ascii=False)

    matched: dict[str, str] = {}
    for table, comment in MOCK_TABLES.items():
        if kw in table.lower() or kw in comment.lower():
            matched[table] = comment

    return json.dumps(matched, ensure_ascii=False)


def execute_readonly_sql(sql: str) -> str:
    try:
        safe_sql = validate_and_rewrite_sql(sql)
    except SQLSandboxError as err:
        return json.dumps(
            {"ok": False, "error_code": err.code, "error": err.message}, ensure_ascii=False
        )
    return json.dumps(
        {"ok": True, "executed_sql": safe_sql, "rows": [{"author_id": 101, "post_count": 12}]},
        ensure_ascii=False,
    )


TOOLS_SCHEMA: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "list_tables",
            "description": "列出数据库中的表名与表注释，可按关键词过滤",
            "parameters": {
                "type": "object",
                "properties": {
                    "keyword": {
                        "type": "string",
                        "description": "可选过滤关键词，例如 user、post；不传则返回全部表",
                    }
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "execute_readonly_sql",
            "description": "在安全只读沙箱中执行单条 SELECT 查询语句",
            "parameters": {
                "type": "object",
                "properties": {
                    "sql": {
                        "type": "string",
                        "description": "要执行的 MySQL SELECT 查询语句",
                    }
                },
                "required": ["sql"],
            },
        },
    },
]
