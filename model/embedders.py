"""
Embedding 编码器：支持远程 API 和本地模型两种后端。
"""

from __future__ import annotations

import json
import time
from typing import List
from urllib.request import Request, urlopen
from urllib.error import URLError

from common.log import logger


class BaseEmbedder:
    """Embedding 编码器抽象基类。"""

    def encode(self, texts: List[str]) -> list:
        raise NotImplementedError

    def encode_single(self, text: str) -> list:
        return self.encode([text])[0]

    @property
    def dim(self) -> int:
        raise NotImplementedError


class RemoteEmbedder(BaseEmbedder):
    """远程 Embedding API，支持 OpenAI 和 DashScope 两种格式。

    参数:
        api_url: API 端点
        api_key: API Key
        model_name: 模型名称
        api_format: "openai" (默认) 或 "dashscope"
    """

    def __init__(self, api_url: str, api_key: str, model_name: str,
                 api_format: str = "openai", timeout: int = 30):
        self.api_url = api_url.rstrip("/")
        self.api_key = api_key
        self.model_name = model_name
        self.api_format = api_format
        self.timeout = timeout
        self._dim: int = 0

    @property
    def dim(self) -> int:
        return self._dim

    def encode(self, texts: List[str]) -> list:
        if self.api_format == "dashscope":
            return self._encode_dashscope(texts)
        return self._encode_openai(texts)

    def _encode_openai(self, texts: List[str]) -> list:
        """OpenAI 兼容格式。"""
        payload = json.dumps({
            "model": self.model_name,
            "input": texts,
            "encoding_format": "float",
        }).encode("utf-8")

        result = self._request(payload)
        data = result.get("data", [])
        if not data:
            raise RuntimeError(f"Embedding API 返回空: {result}")

        embeddings = sorted(data, key=lambda x: x.get("index", 0))
        vectors = [e["embedding"] for e in embeddings]
        self._set_dim(vectors)
        return vectors

    def _encode_dashscope(self, texts: List[str]) -> list:
        """DashScope 格式: input.texts。"""
        payload = json.dumps({
            "model": self.model_name,
            "input": {"texts": texts},
        }).encode("utf-8")

        result = self._request(payload)

        # DashScope 返回: {"output": {"embeddings": [{"text_index": 0, "embedding": [...]}]}}
        output = result.get("output", {})
        embeddings = output.get("embeddings", [])
        if not embeddings:
            raise RuntimeError(f"DashScope Embedding 返回空: {result}")

        embeddings.sort(key=lambda x: x.get("text_index", 0))
        vectors = [e["embedding"] for e in embeddings]
        self._set_dim(vectors)
        return vectors

    def _request(self, payload: bytes) -> dict:
        start = time.time()
        req = Request(
            self.api_url,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
        )
        try:
            with urlopen(req, timeout=self.timeout) as resp:
                result = json.loads(resp.read().decode("utf-8"))
        except URLError as e:
            raise RuntimeError(f"Embedding API 调用失败: {e}") from e
        elapsed = (time.time() - start) * 1000
        logger.debug(
            f"[RemoteEmbedder] {self.api_format} 格式, "
            f"耗时={elapsed:.0f}ms"
        )
        return result

    def _set_dim(self, vectors: list) -> None:
        if not self._dim and vectors:
            self._dim = len(vectors[0])
            logger.info(
                f"[RemoteEmbedder] 模型={self.model_name}, "
                f"维度={self._dim}"
            )

    def encode_single(self, text: str) -> list:
        return self.encode([text])[0]


class DashScopeEmbedder(RemoteEmbedder):
    """DashScope Embedding 便捷类。"""

    def __init__(self, api_key: str, model_name: str = "text-embedding-v4"):
        super().__init__(
            api_url="https://dashscope.aliyuncs.com/api/v1/services/"
                    "embeddings/text-embedding/text-embedding",
            api_key=api_key,
            model_name=model_name,
            api_format="dashscope",
        )
