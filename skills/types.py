"""
技能系统的类型定义。
"""

from __future__ import annotations
from typing import Dict, List, Optional, Any
from dataclasses import dataclass, field


@dataclass
class SkillInstallSpec:
    """安装技能依赖项的规格说明。"""
    kind: str  # brew、pip、npm、download 等
    id: Optional[str] = None
    label: Optional[str] = None
    bins: List[str] = field(default_factory=list)
    os: List[str] = field(default_factory=list)
    formula: Optional[str] = None  # 用于 brew
    package: Optional[str] = None  # 用于 pip/npm
    module: Optional[str] = None
    url: Optional[str] = None  # 用于下载
    archive: Optional[str] = None
    extract: bool = False
    strip_components: Optional[int] = None
    target_dir: Optional[str] = None


@dataclass
class SkillMetadata:
    """来自前置元数据的技能元数据。"""
    always: bool = False  # 始终包含此技能
    default_enabled: bool = True  # 首次发现时的初始启用状态
    skill_key: Optional[str] = None  # 覆盖技能键
    primary_env: Optional[str] = None  # 主要环境变量
    emoji: Optional[str] = None
    homepage: Optional[str] = None
    os: List[str] = field(default_factory=list)  # 支持的操作系统平台
    requires: Dict[str, List[str]] = field(default_factory=dict)  # 依赖条件
    install: List[SkillInstallSpec] = field(default_factory=list)


@dataclass
class Skill:
    """表示从 Markdown 文件加载的技能。"""
    name: str
    description: str
    file_path: str
    base_dir: str
    source: str  # builtin（内置）或 custom（自定义）
    content: str  # 完整的 Markdown 内容
    disable_model_invocation: bool = False
    frontmatter: Dict[str, Any] = field(default_factory=dict)


@dataclass
class SkillEntry:
    """带有解析后元数据的技能条目。"""
    skill: Skill
    metadata: Optional[SkillMetadata] = None
    user_invocable: bool = True  # 用户能否直接调用此技能


@dataclass
class LoadSkillsResult:
    """从目录加载技能的结果。"""
    skills: List[Skill]
    diagnostics: List[str] = field(default_factory=list)


@dataclass
class SkillSnapshot:
    """特定运行时刻的技能快照。"""
    prompt: str  # 格式化后的提示文本
    skills: List[Dict[str, str]]  # 技能信息列表（名称、primary_env）
    resolved_skills: List[Skill] = field(default_factory=list)
    version: Optional[int] = None
