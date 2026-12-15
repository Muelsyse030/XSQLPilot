import asyncio
import json
import os

from sqlpilot_agent.agent.llm_client import create_llm_client
from sqlpilot_agent.agent.mock_tools import TOOLS_SCHEMA, execute_readonly_sql, list_tables

SYSTEM_PROMPT = (
    "你是 SQLPilot 数据分析助手。"
    "回答数据问题前，必须先用 list_tables 查看表结构，"
    "再编写单条 MySQL SELECT 语句调用 execute_readonly_sql 执行。"
    "严禁编造数据；如果工具返回错误，再根据报错修正 SQL 重试。"
)

TOOL_REGISTRY = {
    "list_tables": list_tables,
    "execute_readonly_sql": execute_readonly_sql,
}


def _dispatch_tool(name: str, raw_args: str) -> str:
    func = TOOL_REGISTRY.get(name)
    if func is None:
        return json.dumps({"ok": False, "error": f"未知工具:{name}"}, ensure_ascii=False)
    try:
        args = json.loads(raw_args or "{}")
        return func(**args)
    except (json.JSONDecodeError, TypeError) as err:
        return json.dumps({"ok": False, "error": str(err)}, ensure_ascii=False)


async def run_agent(question: str, max_steps: int = 8) -> str:
    messages = [{"role": "system", "content": SYSTEM_PROMPT}, {"role": "user", "content": question}]
    async with create_llm_client() as client:
        for step in range(1, max_steps + 1):
            resp = await client.chat.completions.create(
                model=os.environ["LLM_MODEL"], messages=messages, tools=TOOLS_SCHEMA
            )
            msg = resp.choices[0].message

            if not msg.tool_calls:
                print(f"[Step {step}] 推理完成")
                return msg.content or ""
            messages.append(
                {
                    "role": "assistant",
                    "content": msg.content or "",
                    "tool_calls": [
                        {
                            "id": tc.id,
                            "type": "function",
                            "function": {
                                "name": tc.function.name,
                                "arguments": tc.function.arguments,
                            },
                        }
                        for tc in msg.tool_calls
                    ],
                }
            )
            for tc in msg.tool_calls:
                print(f"[Step {step}] 调用工具: {tc.function.name}({tc.function.arguments})")
                result = _dispatch_tool(tc.function.name, tc.function.arguments)
                print(f"[Step {step}] 工具返回: {result}")
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": result,
                    }
                )
    return "超过最大推理步数，任务已终止。"


if __name__ == "__main__":
    answer = asyncio.run(run_agent("帮我统计 posts 表里发帖最多的作者是谁"))
    print("\n=== 最终回答 ===\n", answer)
