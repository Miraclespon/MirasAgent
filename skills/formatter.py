"""
技能的前置元数据解析。
"""

import re
import json
from typing import Dict, Any, Optional, List
from type.skills_types import SkillPackageInfo, SkillInstallSpec


def parse_frontmatter(content: str) -> Dict[str, Any]:
    """
    从 Markdown 内容中解析 YAML 风格的前置元数据。

    返回前置元数字段组成的字典。
    """
    frontmatter = {}

    # 匹配 --- 标记之间的前置元数据块
    match = re.match(r'^---\s*\n(.*?)\n---\s*\n', content, re.DOTALL)
    if not match:
        return frontmatter

    frontmatter_text = match.group(1)

    # 尝试使用 PyYAML 进行正确的 YAML 解析
    try:
        import yaml
        frontmatter = yaml.safe_load(frontmatter_text)
        if not isinstance(frontmatter, dict):
            frontmatter = {}
        return frontmatter
    except ImportError:
        # 如果未安装 PyYAML，回退到简单解析
        pass
    except Exception:
        # 如果 YAML 解析失败，回退到简单解析
        pass

    # 简单的 YAML 风格解析（仅支持 key: value 格式）
    # 这是未安装 PyYAML 时的回退方案
    for line in frontmatter_text.split('\n'):
        line = line.strip()
        if not line or line.startswith('#'):
            continue

        if ':' in line:
            key, value = line.split(':', 1)
            key = key.strip()
            value = value.strip()

            # 如果看起来像 JSON，则尝试解析为 JSON
            if value.startswith('{') or value.startswith('['):
                try:
                    value = json.loads(value)
                except json.JSONDecodeError:
                    pass
            # 解析布尔值
            elif value.lower() in ('true', 'false'):
                value = value.lower() == 'true'
            # 解析数字
            elif value.isdigit():
                value = int(value)

            frontmatter[key] = value

    return frontmatter


def parse_metadata(frontmatter: Dict[str, Any]) -> Optional[SkillPackageInfo]:
    """
    从前置元数据中解析技能元数据。

    查找包含技能配置的 JSON 格式 'metadata' 字段。
    """
    metadata_raw = frontmatter.get('metadata')
    if not metadata_raw:
        return None

    # 如果是字符串，尝试解析为 JSON
    if isinstance(metadata_raw, str):
        try:
            metadata_raw = json.loads(metadata_raw)
        except json.JSONDecodeError:
            return None

    if not isinstance(metadata_raw, dict):
        return None

    # 解包嵌套的命名空间（例如 {"openclaw": {...}} 或 {"cowagent": {...}}）
    meta_obj = _unwrap_metadata_namespace(metadata_raw)

    # 解析安装规格
    install_specs = []
    install_raw = meta_obj.get('install', [])
    if isinstance(install_raw, list):
        for spec_raw in install_raw:
            if not isinstance(spec_raw, dict):
                continue

            kind = spec_raw.get('kind', spec_raw.get('type', '')).lower()
            if not kind:
                continue

            spec = SkillInstallSpec(
                kind=kind,
                id=spec_raw.get('id'),
                label=spec_raw.get('label'),
                bins=_normalize_string_list(spec_raw.get('bins')),
                os=_normalize_string_list(spec_raw.get('os')),
                formula=spec_raw.get('formula'),
                package=spec_raw.get('package'),
                module=spec_raw.get('module'),
                url=spec_raw.get('url'),
                archive=spec_raw.get('archive'),
                extract=spec_raw.get('extract', False),
                strip_components=spec_raw.get('stripComponents'),
                target_dir=spec_raw.get('targetDir'),
            )
            install_specs.append(spec)

    # 解析依赖条件
    requires = {}
    requires_raw = meta_obj.get('requires', {})
    if isinstance(requires_raw, dict):
        for key, value in requires_raw.items():
            requires[key] = _normalize_string_list(value)

    return SkillPackageInfo(
        always=meta_obj.get('always', False),
        default_enabled=meta_obj.get('default_enabled', True),
        skill_key=meta_obj.get('skillKey'),
        primary_env=meta_obj.get('primaryEnv'),
        emoji=meta_obj.get('emoji'),
        homepage=meta_obj.get('homepage'),
        os=_normalize_string_list(meta_obj.get('os')),
        requires=requires,
        install=install_specs,
    )


_KNOWN_METADATA_NAMESPACES = {"cowagent", "openclaw"}


def _unwrap_metadata_namespace(metadata_raw: Dict[str, Any]) -> Dict[str, Any]:
    """
    解包单键命名空间包装器，例如 {"cowagent": {...}} 或 {"openclaw": {...}}。
    如果顶层字典恰好只有一个键且匹配已知命名空间，则返回内部字典。
    否则原样返回原始字典。
    """
    keys = set(metadata_raw.keys())
    ns_keys = keys & _KNOWN_METADATA_NAMESPACES
    if len(ns_keys) == 1 and len(keys) == 1:
        ns = ns_keys.pop()
        inner = metadata_raw[ns]
        if isinstance(inner, dict):
            return inner
    return metadata_raw


def _normalize_string_list(value: Any) -> List[str]:
    """将值规范化为字符串列表。"""
    if not value:
        return []

    if isinstance(value, list):
        return [str(v).strip() for v in value if v]

    if isinstance(value, str):
        return [v.strip() for v in value.split(',') if v.strip()]

    return []


def parse_boolean_value(value: Optional[str], default: bool = False) -> bool:
    """从前置元数据中解析布尔值。"""
    if value is None:
        return default

    if isinstance(value, bool):
        return value

    if isinstance(value, str):
        return value.lower() in ('true', '1', 'yes', 'on')

    return default


def get_frontmatter_value(frontmatter: Dict[str, Any], key: str) -> Optional[str]:
    """以前置元数据值作为字符串获取。"""
    value = frontmatter.get(key)
    return str(value) if value is not None else None