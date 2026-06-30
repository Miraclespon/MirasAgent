"""
Embedding 模型加载与文本编码。

支持两种后端：
- remote: 远程 API（默认，快）
- local:  本地模型（回退方案）
"""

from __future__ import annotations

import torch
import torch.nn.functional as F
from transformers import AutoModel, AutoTokenizer

from common.log import logger
from model.embedders import BaseEmbedder


def _last_token_pool(last_hidden_states: torch.Tensor,
                     attention_mask: torch.Tensor) -> torch.Tensor:
    left_padding = (attention_mask[:, -1].sum() == attention_mask.shape[0])
    if left_padding:
        return last_hidden_states[:, -1]
    sequence_lengths = attention_mask.sum(dim=1) - 1
    batch_size = last_hidden_states.shape[0]
    return last_hidden_states[
        torch.arange(batch_size, device=last_hidden_states.device),
        sequence_lengths,
    ]


class LocalEmbedder(BaseEmbedder):
    """本地 Embedding 模型。"""

    def __init__(self, model_path: str, device: str = "auto",
                 max_length: int = 4096, batch_size: int = 32,
                 dtype: torch.dtype = torch.float32):
        self.max_length = max_length
        self.batch_size = batch_size
        self._dim = 0

        if device == "auto":
            self.device = torch.device(
                "cuda" if torch.cuda.is_available() else "cpu"
            )
        else:
            self.device = torch.device(device)

        logger.info(f"[LocalEmbedder] 加载模型: {model_path}")
        self.tokenizer = AutoTokenizer.from_pretrained(
            model_path, trust_remote_code=True, padding_side="left"
        )
        self.model = AutoModel.from_pretrained(
            model_path, trust_remote_code=True, dtype=dtype
        )
        if (self.tokenizer.pad_token is None
                and self.tokenizer.eos_token is not None):
            self.tokenizer.pad_token = self.tokenizer.eos_token

        self.model.to(self.device).eval()
        logger.info(f"[LocalEmbedder] 模型就绪，设备={self.device}")

    @property
    def dim(self) -> int:
        return self._dim

    def encode(self, texts: list[str]) -> list:
        """批量编码文本，返回 L2 归一化的向量列表。"""
        all_embs: list[torch.Tensor] = []
        for i in range(0, len(texts), self.batch_size):
            batch = texts[i:i + self.batch_size]
            encoded = self.tokenizer(
                batch, padding=True, truncation=True,
                max_length=self.max_length, return_tensors="pt",
            )
            encoded = {k: v.to(self.device) for k, v in encoded.items()}
            with torch.no_grad():
                outputs = self.model(**encoded)
                embs = _last_token_pool(
                    outputs.last_hidden_state, encoded["attention_mask"]
                )
                embs = F.normalize(embs, p=2, dim=1)
            all_embs.append(embs.cpu())

        result = torch.cat(all_embs, dim=0)
        if not self._dim:
            self._dim = result.shape[1]
        return result.tolist()


class SkillEncoder:
    """Embedding 编码器门面：委托给 local/remote 后端。"""

    def __init__(self, embedder: BaseEmbedder):
        self._embedder = embedder

    def encode(self, texts: list[str]):
        """批量编码。remote 返回 list, local 返回 torch.Tensor。"""
        return self._embedder.encode(texts)

    def encode_single(self, text: str) -> list:
        """编码单条文本，返回 float 列表。"""
        return self._embedder.encode_single(text)

    @property
    def dim(self) -> int:
        return self._embedder.dim
