"""
用于管理技能生命周期和操作的技能管理器。
"""

import os
import json
from typing import Dict, List, Optional
from pathlib import Path
from common.log import logger
from skills.types import Skill, SkillEntry, SkillSnapshot
from skills.loader import SkillLoader
from skills.formatter import format_skill_entries_for_prompt

SKILLS_CONFIG_FILE = "skills_config.json"


class SkillManager:
    """管理代理的技能。"""

    def __init__(
        self,
        builtin_dir: Optional[str] = None,
        custom_dir: Optional[str] = None,
        config: Optional[Dict] = None,
    ):
        """
        初始化技能管理器。

        :param builtin_dir: 内置技能目录（项目根目录下的 skills/）
        :param custom_dir: 自定义技能目录（工作空间下的 skills/）
        :param config: 配置字典
        """
        project_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        self.builtin_dir = builtin_dir or os.path.join(project_root, 'skills')
        self.custom_dir = custom_dir or os.path.join(project_root, 'workspace', 'skills')
        self.config = config or {}
        self._skills_config_path = os.path.join(self.custom_dir, SKILLS_CONFIG_FILE)

        # skills_config：以名称为键的完整技能元数据
        # { "web-fetch": {"name": ..., "description": ..., "source": ..., "enabled": true}, ... }
        self.skills_config: Dict[str, dict] = {}

        self.loader = SkillLoader()
        self.skills: Dict[str, SkillEntry] = {}

        # 初始化时加载技能
        self.refresh_skills()

    def refresh_skills(self):
        """从内置和自定义目录重新加载所有技能，然后同步配置。"""
        self.skills = self.loader.load_all_skills(
            builtin_dir=self.builtin_dir,
            custom_dir=self.custom_dir,
        )
        self._sync_skills_config()
        logger.debug(f"SkillManager: 已加载 {len(self.skills)} 个技能")

    # ------------------------------------------------------------------
    # skills_config.json 管理
    # ------------------------------------------------------------------
    def _load_skills_config(self) -> Dict[str, dict]:
        """从 custom_dir 加载 skills_config.json。如果未找到则返回空字典。"""
        if not os.path.exists(self._skills_config_path):
            return {}
        try:
            with open(self._skills_config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                return data
        except Exception as e:
            logger.warning(f"[SkillManager] 加载 {SKILLS_CONFIG_FILE} 失败: {e}")
        return {}

    def _save_skills_config(self):
        """将 skills_config 持久化到 custom_dir/skills_config.json。"""
        os.makedirs(self.custom_dir, exist_ok=True)
        try:
            with open(self._skills_config_path, "w", encoding="utf-8") as f:
                json.dump(self.skills_config, f, indent=4, ensure_ascii=False)
        except Exception as e:
            logger.error(f"[SkillManager] 保存 {SKILLS_CONFIG_FILE} 失败: {e}")

    def _sync_skills_config(self):
        """
        将目录扫描到的技能与持久化的配置文件合并。

        - 新技能：使用 metadata.default_enabled 作为初始启用状态。
        - 已有技能：保留其持久化的启用状态。
        - 磁盘上不再存在的技能将被移除。
        - name/description/source 始终从最新扫描结果刷新。
        """
        saved = self._load_skills_config()
        merged: Dict[str, dict] = {}

        for name, entry in self.skills.items():
            skill = entry.skill
            prev = saved.get(name, {})
            category = prev.get("category", "skill")

            if name in saved:
                enabled = prev.get("enabled", True)
            else:
                enabled = entry.metadata.default_enabled if entry.metadata else True

            entry_dict = {
                "name": name,
                "description": skill.description,
                "source": prev.get("source") or skill.source,
                "enabled": enabled,
                "category": category,
            }
            display_name = prev.get("display_name")
            if display_name:
                entry_dict["display_name"] = display_name
            merged[name] = entry_dict

        self.skills_config = merged
        self._save_skills_config()

    def is_skill_enabled(self, name: str) -> bool:
        """
        根据 skills_config 检查技能是否已启用。

        :param name: 技能名称
        :return: 如果已启用则返回 True（不在配置中时默认 True）
        """
        entry = self.skills_config.get(name)
        if entry is None:
            return True
        return entry.get("enabled", True)

    def set_skill_enabled(self, name: str, enabled: bool):
        """
        设置技能的启用状态并持久化。

        :param name: 技能名称
        :param enabled: True 为启用，False 为禁用
        """
        if name not in self.skills_config:
            raise ValueError(f"技能 '{name}' 未在配置中找到")
        self.skills_config[name]["enabled"] = enabled
        self._save_skills_config()

    def get_skills_config(self) -> Dict[str, dict]:
        """
        返回完整的 skills_config 字典（用于查询 API）。

        :return: skills_config 的副本
        """
        return dict(self.skills_config)

    def get_skill(self, name: str) -> Optional[SkillEntry]:
        """
        按名称获取技能。

        :param name: 技能名称
        :return: SkillEntry 或 None（未找到时）
        """
        return self.skills.get(name)

    def list_skills(self) -> List[SkillEntry]:
        """
        获取所有已加载的技能。

        :return: 所有技能条目的列表
        """
        return list(self.skills.values())

    @staticmethod
    def _normalize_skill_filter(skill_filter: Optional[List[str]]) -> Optional[List[str]]:
        """将 skill_filter 列表规范化为拍平后的名称列表。"""
        if skill_filter is None:
            return None
        normalized = []
        for item in skill_filter:
            if isinstance(item, str):
                name = item.strip()
                if name:
                    normalized.append(name)
            elif isinstance(item, list):
                for subitem in item:
                    if isinstance(subitem, str):
                        name = subitem.strip()
                        if name:
                            normalized.append(name)
        return normalized or None

    def filter_skills(
        self,
        skill_filter: Optional[List[str]] = None,
        include_disabled: bool = False,
    ) -> List[SkillEntry]:
        """
        筛选符合条件的技能（已启用 + 满足依赖条件）。

        :param skill_filter: 要包含的技能名称列表（None 表示全部）
        :param include_disabled: 是否包含已禁用的技能
        :return: 筛选后的符合条件的技能条目列表
        """
        from skills.config import should_include_skill

        entries = list(self.skills.values())

        entries = [e for e in entries if should_include_skill(e, self.config)]

        normalized = self._normalize_skill_filter(skill_filter)
        if normalized is not None:
            entries = [e for e in entries if e.skill.name in normalized]

        if not include_disabled:
            entries = [e for e in entries if self.is_skill_enabled(e.skill.name)]

        from config import conf
        if not conf().get("knowledge", True):
            entries = [e for e in entries if e.skill.name != "knowledge-wiki"]

        return entries

    def filter_unavailable_skills(
        self,
        skill_filter: Optional[List[str]] = None,
    ) -> tuple:
        """
        查找已启用但未满足依赖条件的技能。

        :param skill_filter: 可选的要包含的技能名称列表
        :return: (entries, missing_map) 元组，其中 missing_map 将
                 技能名称映射到其缺失依赖条件的字典
        """
        from skills.config import should_include_skill, get_missing_requirements

        entries = list(self.skills.values())

        # 仅检查已启用的技能
        entries = [e for e in entries if self.is_skill_enabled(e.skill.name)]

        normalized = self._normalize_skill_filter(skill_filter)
        if normalized is not None:
            entries = [e for e in entries if e.skill.name in normalized]

        # 只保留那些 should_include_skill 返回 False 的技能（依赖条件未满足）
        unavailable = []
        missing_map: Dict[str, dict] = {}
        for e in entries:
            if not should_include_skill(e, self.config):
                missing = get_missing_requirements(e)
                if missing:
                    unavailable.append(e)
                    missing_map[e.skill.name] = missing

        return unavailable, missing_map

    def build_skills_prompt(
        self,
        skill_filter: Optional[List[str]] = None,
    ) -> str:
        """
        构建格式化的提示语，包含可用技能
        以及不可用技能的简要设置提示。

        :param skill_filter: 可选的要包含的技能名称列表
        :return: 格式化后的技能提示语
        """
        from common.log import logger
        from skills.formatter import format_unavailable_skills_for_prompt

        eligible = self.filter_skills(skill_filter=skill_filter, include_disabled=False)
        logger.debug(f"[SkillManager] 符合条件的技能：{len(eligible)} 个（共 {len(self.skills)} 个）")
        if eligible:
            skill_names = [e.skill.name for e in eligible]
            logger.debug(f"[SkillManager] 符合条件的技能列表：{skill_names}")

        result = format_skill_entries_for_prompt(eligible)

        unavailable, missing_map = self.filter_unavailable_skills(skill_filter=skill_filter)
        if unavailable:
            unavailable_names = [e.skill.name for e in unavailable]
            logger.debug(f"[SkillManager] 不可用的技能（需要设置）：{unavailable_names}")
            result += format_unavailable_skills_for_prompt(unavailable, missing_map)

        logger.debug(f"[SkillManager] 生成的提示语长度：{len(result)}")
        return result

    def build_skill_snapshot(
        self,
        skill_filter: Optional[List[str]] = None,
        version: Optional[int] = None,
    ) -> SkillSnapshot:
        """
        为特定运行构建技能快照。

        :param skill_filter: 可选的要包含的技能名称列表
        :param version: 快照的可选版本号
        :return: SkillSnapshot
        """
        entries = self.filter_skills(skill_filter=skill_filter, include_disabled=False)
        prompt = format_skill_entries_for_prompt(entries)

        skills_info = []
        resolved_skills = []

        for entry in entries:
            skills_info.append({
                'name': entry.skill.name,
                'primary_env': entry.metadata.primary_env if entry.metadata else None,
            })
            resolved_skills.append(entry.skill)

        return SkillSnapshot(
            prompt=prompt,
            skills=skills_info,
            resolved_skills=resolved_skills,
            version=version,
        )

    def sync_skills_to_workspace(self, target_workspace_dir: str):
        """
        将所有已加载的技能同步到目标工作空间目录。

        适用于需要复制技能的沙箱环境。

        :param target_workspace_dir: 目标工作空间目录
        """
        import shutil

        target_skills_dir = os.path.join(target_workspace_dir, 'skills')

        # 移除已有的技能目录
        if os.path.exists(target_skills_dir):
            shutil.rmtree(target_skills_dir)

        # 创建新的技能目录
        os.makedirs(target_skills_dir, exist_ok=True)

        # 复制每个技能
        for entry in self.skills.values():
            skill_name = entry.skill.name
            source_dir = entry.skill.base_dir
            target_dir = os.path.join(target_skills_dir, skill_name)

            try:
                shutil.copytree(source_dir, target_dir)
                logger.debug(f"已同步技能 '{skill_name}' 到 {target_dir}")
            except Exception as e:
                logger.warning(f"同步技能 '{skill_name}' 失败: {e}")

        logger.info(f"已同步 {len(self.skills)} 个技能到 {target_skills_dir}")

    def get_skill_by_key(self, skill_key: str) -> Optional[SkillEntry]:
        """
        通过技能键（可能与名称不同）获取技能。

        :param skill_key: 要查找的技能键
        :return: SkillEntry 或 None
        """
        for entry in self.skills.values():
            if entry.metadata and entry.metadata.skill_key == skill_key:
                return entry
            if entry.skill.name == skill_key:
                return entry
        return None
