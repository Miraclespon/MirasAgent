"""
Reranker 精排：支持 LLM 远程打分和本地模型两种后端。
"""

from __future__ import annotations

import json
from typing import List, Dict, Any

from common.log import logger


class BaseReranker:
    """Reranker 抽象基类。"""

    def rerank(self, query: str, candidates: List[Dict[str, Any]],
               top_n: int = 5) -> List[Dict[str, Any]]:
        """对候选列表打分重排。"""
        raise NotImplementedError


class RemoteReranker(BaseReranker):
    """通过远程 Rerank API 打分。

    支持阿里云百炼、Qwen 等兼容 text-rerank 接口的服务。
    """

    def __init__(self, api_url: str, api_key: str, model_name: str,
                 timeout: int = 30):
        self.api_url = api_url.rstrip("/")
        self.api_key = api_key
        self.model_name = model_name
        self.timeout = timeout

    def rerank(self, query: str, candidates: List[Dict[str, Any]],
               top_n: int = 5) -> List[Dict[str, Any]]:
        if not candidates:
            return []

        if len(candidates) == 1:
            return [{
                "skill_id": candidates[0]["skill_id"],
                "name": candidates[0].get("name", candidates[0]["skill_id"]),
                "score": 1.0,
                "metadata": {},
            }]

        documents = [
            self._format_doc(c) for c in candidates
        ]

        import time
        from urllib.request import Request, urlopen
        from urllib.error import URLError

        payload = json.dumps({
            "model": self.model_name,
            "query": query,
            "documents": documents,
            "top_n": min(top_n, len(candidates)),
        }).encode("utf-8")

        req = Request(
            self.api_url,
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
        )

        start = time.time()
        try:
            with urlopen(req, timeout=self.timeout) as resp:
                result = json.loads(resp.read().decode("utf-8"))
        except URLError as e:
            raise RuntimeError(f"Rerank API 调用失败: {e}") from e

        elapsed = (time.time() - start) * 1000
        results = result.get("results", [])
        logger.info(
            f"[RemoteReranker] 打分 {len(candidates)} 个候选, "
            f"返回 {len(results)} 个结果, 耗时={elapsed:.0f}ms"
        )

        scored = []
        for r in results:
            idx = r.get("index", -1)
            score = r.get("relevance_score", 0.0)
            if 0 <= idx < len(candidates):
                c = candidates[idx]
                scored.append({
                    "skill_id": c["skill_id"],
                    "name": c.get("name", c["skill_id"]),
                    "score": float(score),
                    "metadata": {
                        k: v for k, v in c.items()
                        if k not in ("skill_id", "name")
                    },
                })

        return scored[:top_n]

    def _format_doc(self, c: Dict[str, Any]) -> str:
        name = c.get("name", c["skill_id"])
        desc = (c.get("description", ""))[:300]
        body = (c.get("body", ""))[:1500]
        return f"技能名: {name}\n描述: {desc}\n正文: {body}"


class LLMReranker(BaseReranker):
    """使用 Agent LLM 对候选技能进行批量打分排序。

    一次 API 调用对所有候选打分，避免逐个调用的延迟。
    """

    def __init__(self, llm_call):
        """
        llm_call: 函数 (prompt: str) -> str，调用 LLM 返回文本响应。
        """
        self._llm = llm_call

    def rerank(self, query: str, candidates: List[Dict[str, Any]],
               top_n: int = 5) -> List[Dict[str, Any]]:
        if not candidates:
            return []

        if len(candidates) == 1:
            return [{
                "skill_id": candidates[0]["skill_id"],
                "name": candidates[0].get("name", candidates[0]["skill_id"]),
                "score": 0.0,
                "metadata": {},
            }]

        prompt = self._build_rerank_prompt(query, candidates)
        raw = self._llm(prompt)

        scores = self._parse_scores(raw, len(candidates))
        if len(scores) != len(candidates):
            logger.warning(
                f"[LLMReranker] 解析分数数量不匹配: "
                f"期望 {len(candidates)}，实际 {len(scores)}，使用默认排序"
            )
            scores = [0.0] * len(candidates)

        ranked = sorted(
            zip(candidates, scores), key=lambda x: x[1], reverse=True
        )

        result = []
        for c, s in ranked[:top_n]:
            result.append({
                "skill_id": c["skill_id"],
                "name": c.get("name", c["skill_id"]),
                "score": s,
                "metadata": {
                    k: v for k, v in c.items()
                    if k not in ("skill_id", "name")
                },
            })
        return result

    def _build_rerank_prompt(self, query: str,
                              candidates: List[Dict[str, Any]]) -> str:
        lines = []
        for i, c in enumerate(candidates):
            name = c.get("name", c["skill_id"])
            desc = (c.get("description", ""))[:300]
            body = (c.get("body", ""))[:1000]
            lines.append(
                f"[{i}] 技能名: {name}\n"
                f"    描述: {desc}\n"
                f"    正文: {body}"
            )

        return (
            f"任务：根据用户查询，判断以下 {len(candidates)} 个技能的"
            f"相关度并打分。\n\n"
            f"用户查询：{query}\n\n"
            f"候选技能：\n"
            f"{chr(10).join(lines)}\n\n"
            f"要求：\n"
            f"1. 给每个技能打分（0.0 ~ 10.0），10.0 表示最相关\n"
            f"2. 只返回 JSON 数组，格式："
            f'[{{"index": 0, "score": 9.5, "reason": "一句话理由"}}]\n'
            f"3. 按相关度从高到低排列"
        )

    def _parse_scores(self, raw: str, count: int) -> List[float]:
        try:
            raw = raw.strip()
            if raw.startswith("```"):
                lines = raw.split("\n")
                raw = "\n".join(
                    line for line in lines
                    if not line.startswith("```")
                ).strip()
            items = json.loads(raw)
            if not isinstance(items, list):
                return []
            scored = [0.0] * count
            for item in items:
                idx = item.get("index", -1)
                score = item.get("score", 0.0)
                if 0 <= idx < count:
                    scored[idx] = float(score)
            return scored
        except (json.JSONDecodeError, ValueError):
            return []
