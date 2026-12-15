import asyncio
import os

from dotenv import load_dotenv
from openai import AsyncOpenAI


def create_llm_client() -> AsyncOpenAI:
    load_dotenv()
    return AsyncOpenAI(api_key=os.environ["LLM_API_KEY"], base_url=os.environ["LLM_BASE_URL"])


async def _somke_test() -> None:
    async with create_llm_client() as client:
        resp = await client.chat.completions.create(
            model=os.environ["LLM_MODEL"],
            messages=[
                {"role": "system", "content": "你是一个精通 MySQL 的后端专家，回答简洁。"},
                {"role": "user", "content": "用一句话解释什么是 MySQL 的 EXPLAIN"},
            ],
        )
    print(resp.choices[0].message.content)
    print(resp.usage.total_tokens)


if __name__ == "__main__":
    asyncio.run(_somke_test())
