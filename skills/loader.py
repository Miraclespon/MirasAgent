"""
用于从目录发现和加载技能的技能加载器。
"""

import os
from pathlib import Path
from typing import List, Optional, Dict
from common.log import logger
from skills.types import Skill, SkillEntry, LoadSkillsResult, SkillMetadata
from skills.frontmatter import parse_frontmatter, parse_metadata, parse_boolean_value, get_frontmatter_value


class SkillLoader:
    """从各种目录加载技能。"""

    def __init__(self):
        pass

    def load_skills_from_dir(self, dir_path: str, source: str) -> LoadSkillsResult:
        """
        从目录加载技能。

        发现规则：
        - 根目录下的直接 .md 文件
        - 子目录下的递归 SKILL.md 文件

        :param dir_path: 要扫描的目录路径
        :param source: 来源标识符（'builtin' 或 'custom'）
        :return: 包含技能和诊断信息的 LoadSkillsResult
        """
        skills = []
        diagnostics = []

        if not os.path.exists(dir_path):
            diagnostics.append(f"目录不存在: {dir_path}")
            return LoadSkillsResult(skills=skills, diagnostics=diagnostics)

        if not os.path.isdir(dir_path):
            diagnostics.append(f"路径不是目录: {dir_path}")
            return LoadSkillsResult(skills=skills, diagnostics=diagnostics)

        # 从根级别的 .md 文件和子目录加载技能
        result = self._load_skills_recursive(dir_path, source, include_root_files=True)

        return result

    def _load_skills_recursive(
        self,
        dir_path: str,
        source: str,
        include_root_files: bool = False
    ) -> LoadSkillsResult:
        """
        递归地从目录加载技能。

        如果子目录包含自己的 SKILL.md，则将其视为一个独立的技能（或技能集合），
        并且不会进一步扫描其子目录。这可以防止集合内的子技能
        （例如 style-collection/style-anjing）被列为
        独立的顶层技能。

        :param dir_path: 要扫描的目录
        :param source: 来源标识符
        :param include_root_files: 是否包含根级别的 .md 文件
        :return: LoadSkillsResult
        """
        skills = []
        diagnostics = []

        try:
            entries = os.listdir(dir_path)
        except Exception as e:
            diagnostics.append(f"无法列出目录 {dir_path}: {e}")
            return LoadSkillsResult(skills=skills, diagnostics=diagnostics)

        # 如果此目录有自己的 SKILL.md，则加载它并停止递归。
        # 子目录是该技能的内部资源。
        if not include_root_files and 'SKILL.md' in entries:
            skill_md_path = os.path.join(dir_path, 'SKILL.md')
            if os.path.isfile(skill_md_path):
                skill_result = self._load_skill_from_file(skill_md_path, source)
                if skill_result.skills:
                    skills.extend(skill_result.skills)
                diagnostics.extend(skill_result.diagnostics)
                return LoadSkillsResult(skills=skills, diagnostics=diagnostics)

        for entry in entries:
            if entry.startswith('.'):
                continue

            if entry in ('node_modules', '__pycache__', 'venv', '.git'):
                continue

            full_path = os.path.join(dir_path, entry)

            if os.path.isdir(full_path):
                sub_result = self._load_skills_recursive(full_path, source, include_root_files=False)
                skills.extend(sub_result.skills)
                diagnostics.extend(sub_result.diagnostics)
                continue

            if not os.path.isfile(full_path):
                continue

            is_root_md = include_root_files and entry.endswith('.md') and entry.upper() != 'README.MD'

            if not is_root_md:
                continue

            skill_result = self._load_skill_from_file(full_path, source)
            if skill_result.skills:
                skills.extend(skill_result.skills)
            diagnostics.extend(skill_result.diagnostics)

        return LoadSkillsResult(skills=skills, diagnostics=diagnostics)

    def _load_skill_from_file(self, file_path: str, source: str) -> LoadSkillsResult:
        """
        从 Markdown 文件加载单个技能。

        :param file_path: 技能 Markdown 文件的路径
        :param source: 来源标识符
        :return: LoadSkillsResult
        """
        diagnostics = []

        try:
            with open(file_path, 'r', encoding='utf-8') as f:
                content = f.read()
        except Exception as e:
            diagnostics.append(f"无法读取技能文件 {file_path}: {e}")
            return LoadSkillsResult(skills=[], diagnostics=diagnostics)

        # 解析前置元数据
        frontmatter = parse_frontmatter(content)

        # 获取技能名称和描述
        skill_dir = os.path.dirname(file_path)
        parent_dir_name = os.path.basename(skill_dir)

        name = frontmatter.get('name', parent_dir_name)
        description = frontmatter.get('description', '')

        # 规范化名称（处理字符串和列表两种情况）
        if isinstance(name, list):
            name = name[0] if name else parent_dir_name
        elif not isinstance(name, str):
            name = str(name) if name else parent_dir_name

        # 规范化描述（处理字符串和列表两种情况）
        if isinstance(description, list):
            description = ' '.join(str(d) for d in description if d)
        elif not isinstance(description, str):
            description = str(description) if description else ''

        # 特殊处理 linkai-agent：从 config.json 动态加载应用
        # if name == 'linkai-agent':
        #     description = self._load_linkai_agent_description(skill_dir, description)

        if not description or not description.strip():
            diagnostics.append(f"技能 {name} 没有描述: {file_path}")
            return LoadSkillsResult(skills=[], diagnostics=diagnostics)

        # 解析 disable-model-invocation 标志
        disable_model_invocation = parse_boolean_value(
            get_frontmatter_value(frontmatter, 'disable-model-invocation'),
            default=False
        )

        # 创建技能对象
        skill = Skill(
            name=name,
            description=description,
            file_path=file_path,
            base_dir=skill_dir,
            source=source,
            content=content,
            disable_model_invocation=disable_model_invocation,
            frontmatter=frontmatter,
        )

        return LoadSkillsResult(skills=[skill], diagnostics=diagnostics)

    # def _load_linkai_agent_description(self, skill_dir: str, default_description: str) -> str:
    #     """
    #     从 config.json 动态加载 LinkAI 代理描述。
    #
    #     :param skill_dir: 技能目录
    #     :param default_description: 来自 SKILL.md 的默认描述
    #     :return: 包含应用列表的动态描述
    #     """
    #     import json
    #
    #     config_path = os.path.join(skill_dir, "config.json")
    #
    #     if not os.path.exists(config_path):
    #         logger.debug(f"[SkillLoader] linkai-agent 跳过：未找到 config.json")
    #         return ""
    #
    #     try:
    #         with open(config_path, 'r', encoding='utf-8') as f:
    #             config = json.load(f)
    #
    #         apps = config.get("apps", [])
    #         if not apps:
    #             return default_description
    #
    #         # 构建包含应用详细信息的动态描述
    #         app_descriptions = "; ".join([
    #             f"{app['app_name']}({app['app_code']}: {app['app_description']})"
    #             for app in apps
    #         ])
    #
    #         return f"调用 LinkAI 应用/工作流。{app_descriptions}"
    #
    #     except Exception as e:
    #         logger.warning(f"[SkillLoader] 加载 linkai-agent 配置失败: {e}")
    #         return default_description

    def load_all_skills(
        self,
        builtin_dir: Optional[str] = None,
        custom_dir: Optional[str] = None,
    ) -> Dict[str, SkillEntry]:
        """
        从内置和自定义目录加载技能。

        优先级（从低到高）：
        1. builtin  — 项目内置的 skills/
        2. custom   — 用户自定义的 skills/

        同名的自定义技能会覆盖内置技能。

        :param builtin_dir: 内置技能目录
        :param custom_dir: 自定义技能目录
        :return: 技能名称到 SkillEntry 的映射字典
        """
        skill_map: Dict[str, SkillEntry] = {}
        all_diagnostics = []

        # 加载内置技能（较低优先级）
        if builtin_dir and os.path.exists(builtin_dir):
            result = self.load_skills_from_dir(builtin_dir, source='builtin')
            all_diagnostics.extend(result.diagnostics)
            for skill in result.skills:
                entry = self._create_skill_entry(skill)
                skill_map[skill.name] = entry

        # 加载自定义技能（较高优先级，覆盖内置技能）
        if custom_dir and os.path.exists(custom_dir):
            result = self.load_skills_from_dir(custom_dir, source='custom')
            all_diagnostics.extend(result.diagnostics)
            for skill in result.skills:
                entry = self._create_skill_entry(skill)
                skill_map[skill.name] = entry

        # 记录诊断信息
        if all_diagnostics:
            logger.debug(f"技能加载诊断信息：{len(all_diagnostics)} 个问题")
            for diag in all_diagnostics[:5]:
                logger.debug(f"  - {diag}")

        logger.debug(f"共加载 {len(skill_map)} 个技能")

        return skill_map

    def _create_skill_entry(self, skill: Skill) -> SkillEntry:
        """
        从 Skill 创建带有解析后元数据的 SkillEntry。

        :param skill: 要为其创建条目的技能
        :return: 包含元数据的 SkillEntry
        """
        metadata = parse_metadata(skill.frontmatter)

        # 解析 user-invocable 标志
        user_invocable = parse_boolean_value(
            get_frontmatter_value(skill.frontmatter, 'user-invocable'),
            default=True
        )

        return SkillEntry(
            skill=skill,
            metadata=metadata,
            user_invocable=user_invocable,
        )
