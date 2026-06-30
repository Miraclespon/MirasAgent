"""
基于 Chroma 的技能向量索引管理。
"""

from __future__ import annotations

from typing import Dict, List, Optional

import chromadb
from chromadb.config import Settings

from common.log import logger
from skills.skill_encoder import SkillEncoder
from skills.skill_format import format_skill_struct


class SkillIndexer:
    """管理技能向量的 Chroma 持久化索引。"""

    COLLECTION_NAME = "skills"

    def __init__(self, encoder: SkillEncoder,
                 persist_dir: str = ".skills_index"):
        self.encoder = encoder
        self.client = chromadb.PersistentClient(
            path=persist_dir,
            settings=Settings(anonymized_telemetry=False),
        )
        self.collection = self.client.get_or_create_collection(
            name=self.COLLECTION_NAME,
            metadata={"hnsw:space": "cosine"},
        )

    def build_index(self, skill_map: Dict[str, object]) -> None:
        """全量构建索引。先清空现有数据，再逐个写入。"""
        existing = self.collection.get()
        if existing["ids"]:
            self.collection.delete(ids=existing["ids"])

        ids = []
        embeddings = []
        metadatas = []
        documents = []

        for skill_id, entry in skill_map.items():
            skill = entry.skill
            text = format_skill_struct(skill.name, skill.description,
                                        skill.content)
            emb = self.encoder.encode_single(text)
            ids.append(skill_id)
            embeddings.append(emb)
            metadatas.append({
                "name": skill.name or "",
                "description": (skill.description or "")[:500],
                "file_path": skill.file_path or "",
                "source": str(skill.source) if skill.source else "builtin",
                "active": True,
            })
            documents.append(text)

        if ids:
            self.collection.add(
                ids=ids, embeddings=embeddings,
                metadatas=metadatas, documents=documents,
            )

        logger.info(f"[SkillIndexer] 全量构建完成: {len(ids)} 个技能")

    def sync(self, skill_map: Dict[str, object]) -> dict:
        """增量同步：对比文件系统与 Chroma，处理新增和删除。"""
        fs_ids = set(skill_map.keys())
        existing = self.collection.get()
        db_ids = set(existing["ids"]) if existing["ids"] else set()

        to_add = fs_ids - db_ids
        to_deactivate = db_ids - fs_ids

        for skill_id in to_add:
            entry = skill_map[skill_id]
            self.add_skill(skill_id, entry)

        for skill_id in to_deactivate:
            self.deactivate_skill(skill_id)

        total = len(existing["ids"]) if existing["ids"] else 0
        inactive = (
            sum(1 for m in (existing["metadatas"] or [])
                if not m.get("active", True))
            if existing["metadatas"] else 0
        )
        if total > 0 and inactive / total > 0.2:
            logger.info(
                f"[SkillIndexer] 非活跃技能占比 {inactive}/{total}，"
                f"建议全量 rebuild"
            )

        logger.info(
            f"[SkillIndexer] sync 完成: 新增 {len(to_add)}, "
            f"失效 {len(to_deactivate)}"
        )
        return {"added": len(to_add), "deactivated": len(to_deactivate)}

    def add_skill(self, skill_id: str, entry: object) -> None:
        """增量添加单个技能到索引。"""
        skill = entry.skill
        text = format_skill_struct(skill.name, skill.description,
                                    skill.content)
        emb = self.encoder.encode_single(text)
        self.collection.add(
            ids=[skill_id],
            embeddings=[emb],
            metadatas=[{
                "name": skill.name or "",
                "description": (skill.description or "")[:500],
                "file_path": skill.file_path or "",
                "source": str(skill.source) if skill.source else "builtin",
                "active": True,
            }],
            documents=[text],
        )
        logger.debug(f"[SkillIndexer] 新增技能: {skill_id}")

    def deactivate_skill(self, skill_id: str) -> None:
        """软删除：标记 active=False，向量保留。"""
        self.collection.update(
            ids=[skill_id],
            metadatas=[{"active": False}],
        )
        logger.debug(f"[SkillIndexer] 失效技能: {skill_id}")

    def remove_skill(self, skill_id: str) -> None:
        """硬删除：从 Chroma 中物理移除。"""
        self.collection.delete(ids=[skill_id])
        logger.debug(f"[SkillIndexer] 硬删除技能: {skill_id}")

    def get_ids(self) -> List[str]:
        """获取索引中所有技能 ID。"""
        result = self.collection.get()
        return result["ids"] if result["ids"] else []

    def count_active(self) -> int:
        """获取活跃技能数量。"""
        result = self.collection.get(where={"active": True})
        return len(result["ids"]) if result["ids"] else 0
