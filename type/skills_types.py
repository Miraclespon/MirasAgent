"""
技能系统的类型定义。
"""

from __future__ import annotations

from enum import Enum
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
class SkillPackageInfo:
    """技能包信息：安装依赖、平台兼容性等运行时配置。"""
    always: bool = False  # 始终包含此技能
    default_enabled: bool = True  # 首次发现时的初始启用状态
    skill_key: Optional[str] = None  # 覆盖技能键
    primary_env: Optional[str] = None  # 主要环境变量
    emoji: Optional[str] = None
    homepage: Optional[str] = None
    os: List[str] = field(default_factory=list)  # 支持的操作系统平台
    requires: Dict[str, List[str]] = field(default_factory=dict)  # 依赖条件
    install: List[SkillInstallSpec] = field(default_factory=list)
    params: List[ParamDef] = field(default_factory=list)


@dataclass
class Skill:
    """表示从 Markdown 文件加载的技能。"""
    name: str
    description: str
    file_path: str
    base_dir: str
    source: SkillSource
    content: str  # 完整的 Markdown 内容
    disable_model_invocation: bool = False
    frontmatter: Dict[str, Any] = field(default_factory=dict)


class SkillSource(Enum):
    BUILTIN = "builtin" # 内置技能
    CUSTOM = "custom" # 自定义技能

@dataclass
class SkillEntry:
    """是Skill类运行时包装层，Skill类是文件映射类"""
    skill: Skill
    packageInfo: Optional[SkillPackageInfo] = None
    user_invocable: bool = True  # 用户能否直接调用此技能


@dataclass
class LoadSkillsResult:
    """从目录加载技能的结果。"""
    skills: List[Skill]
    # 加载过程中出现的错误
    # 是加载过程中的非致命警告列表。加载器不会因为某个技能有问题就抛异常，而是把问题记下来，继续加载其他技能。
    diagnostics: List[str] = field(default_factory=list)


@dataclass
class SkillSnapshot:
    """特定运行时刻的技能快照。"""
    prompt: str  # 格式化后的提示文本
    skills: List[Dict[str, str]]  # 技能信息列表（名称、primary_env）
    resolved_skills: List[Skill] = field(default_factory=list)
    version: Optional[int] = None


@dataclass
class ParamDef:
    """技能参数定义，来自 frontmatter metadata.params。"""
    name: str
    type: str = "string"      # "string" | "number" | "boolean" | "file"
    required: bool = False
    description: str = ""


@dataclass
class RankedSkill:
    """重排后的技能条目，含置信度分数。"""
    skill_id: str
    name: str
    score: float
    metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class RouteResult:
    """SkillRouter 路由结果。"""
    skill: Optional[SkillEntry] = None
    params: Dict[str, Any] = field(default_factory=dict)
    candidates: List[RankedSkill] = field(default_factory=list)
    score: float = 0.0
