"""
LLM 客户端管理。

初始化 Anthropic-compatible 客户端，供整个项目使用。
"""

import os
from dotenv import load_dotenv
from pathlib import Path
from anthropic import Anthropic

from common.log import logger

WORKDIR = Path(__file__).parent.parent.resolve()
load_dotenv(WORKDIR / '.env', override=True)

client = Anthropic(
    base_url=os.getenv('BASE_URL', 'https://api.deepseek.com/anthropic'),
    api_key=os.getenv('API_KEY'),
)

MODEL = os.getenv('MODEL_NAME', 'deepseek-v4-flash')

logger.info(f"[LLM] 客户端就绪: model={MODEL}, base_url={client.base_url}")


def chat(prompt: str, max_tokens: int = 1024) -> str:
    """快捷调用：发送一条 user 消息，返回文本响应。"""
    resp = client.messages.create(
        model=MODEL,
        max_tokens=max_tokens,
        messages=[{"role": "user", "content": prompt}],
    )
    return resp.content[0].text
