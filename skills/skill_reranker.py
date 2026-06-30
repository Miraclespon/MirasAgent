"""
Reranker 精排：支持 LLM 远程打分和本地模型两种后端。
"""

from __future__ import annotations

from typing import Dict, List, Any

import torch
from transformers import AutoModelForCausalLM, AutoTokenizer

from common.log import logger
from model.rerankers import BaseReranker
from skills.skill_format import format_rerank_prompt


def _get_reranker_template_tokens(tokenizer) -> tuple:
    prefix = (
        '<|im_start|>system\nJudge whether the Document meets the '
        'requirements based on the Query and the Instruct provided. '
        'Note that the answer can only be "yes" or "no".'
        '<|im_end|>\n<|im_start|>user\n'
    )
    suffix = '<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n'
    prefix_tokens = tokenizer.encode(prefix, add_special_tokens=False)
    suffix_tokens = tokenizer.encode(suffix, add_special_tokens=False)
    return prefix_tokens, suffix_tokens


def _tokenize_reranker_text(text: str, tokenizer, prefix_tokens,
                            suffix_tokens, max_length: int) -> list[int]:
    inputs = tokenizer(
        text, padding=False, truncation=True,
        max_length=max_length - len(prefix_tokens) - len(suffix_tokens),
        return_attention_mask=False,
    )
    return prefix_tokens + inputs["input_ids"] + suffix_tokens


class LocalReranker(BaseReranker):
    """本地 Causal LM 重排器。"""

    def __init__(self, model_path: str, device: str = "auto",
                 max_length: int = 4096, batch_size: int = 8,
                 dtype: torch.dtype = torch.float32):
        self.max_length = max_length
        self.batch_size = batch_size

        if device == "auto":
            self.device = torch.device(
                "cuda" if torch.cuda.is_available() else "cpu"
            )
        else:
            self.device = torch.device(device)

        logger.info(f"[LocalReranker] 加载模型: {model_path}")
        self.tokenizer = AutoTokenizer.from_pretrained(
            model_path, padding_side="left", trust_remote_code=True,
        )
        self.model = AutoModelForCausalLM.from_pretrained(
            model_path, dtype=dtype, trust_remote_code=True,
        )
        if (self.tokenizer.pad_token is None
                and self.tokenizer.eos_token is not None):
            self.tokenizer.pad_token = self.tokenizer.eos_token

        self.model.to(self.device).eval()
        self._prefix_tokens, self._suffix_tokens = \
            _get_reranker_template_tokens(self.tokenizer)
        logger.info(f"[LocalReranker] 模型就绪，设备={self.device}")

    def rerank(self, query: str, candidates: List[Dict[str, Any]],
               top_n: int = 5) -> List[Dict[str, Any]]:
        if not candidates:
            return []

        scores = self._score_candidates(query, candidates)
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

    def _score_candidates(self, query: str,
                          candidates: List[Dict[str, Any]]) -> List[float]:
        token_yes = self.tokenizer.convert_tokens_to_ids("yes")
        token_no = self.tokenizer.convert_tokens_to_ids("no")
        pad_id = (self.tokenizer.pad_token_id
                  if self.tokenizer.pad_token_id is not None else 0)

        texts = [
            format_rerank_prompt(
                query,
                c.get("name", ""),
                c.get("description", ""),
                c.get("body", ""),
            )
            for c in candidates
        ]

        tokenized = [
            _tokenize_reranker_text(
                t, self.tokenizer, self._prefix_tokens,
                self._suffix_tokens, self.max_length,
            )
            for t in texts
        ]

        scores: list[float] = []
        for i in range(0, len(tokenized), self.batch_size):
            batch_ids = tokenized[i:i + self.batch_size]
            max_len = max(len(x) for x in batch_ids)
            padded, masks = [], []
            for ids in batch_ids:
                pad_len = max_len - len(ids)
                padded.append([pad_id] * pad_len + ids)
                masks.append([0] * pad_len + [1] * len(ids))

            input_ids = torch.tensor(padded, dtype=torch.long,
                                     device=self.device)
            attention_mask = torch.tensor(masks, dtype=torch.long,
                                          device=self.device)

            with torch.no_grad():
                logits = self.model(
                    input_ids=input_ids, attention_mask=attention_mask
                ).logits[:, -1, :]
                batch_scores = (
                    logits[:, token_yes] - logits[:, token_no]
                ).float().cpu().tolist()
            scores.extend(batch_scores)

        return scores


class SkillReranker:
    """Reranker 门面：委托给 LLM/本地 后端。"""

    def __init__(self, reranker: BaseReranker):
        self._reranker = reranker

    def rerank(self, query: str, candidates: List[Dict[str, Any]],
               top_n: int = 5) -> List[Dict[str, Any]]:
        return self._reranker.rerank(query, candidates, top_n)
