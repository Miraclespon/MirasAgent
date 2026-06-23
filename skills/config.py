"""
技能的配置支持。
"""

import os
import platform
from typing import Dict, Optional, List
from agent.skills.types import SkillEntry


def resolve_runtime_platform() -> str:
    """获取当前运行时平台。"""
    return platform.system().lower()


def has_binary(bin_name: str) -> bool:
    """
    检查二进制文件是否在 PATH 中可用。

    :param bin_name: 要检查的二进制名称
    :return: 如果二进制文件可用则返回 True
    """
    import shutil
    return shutil.which(bin_name) is not None


def has_any_binary(bin_names: List[str]) -> bool:
    """
    检查给定的二进制文件中是否有任意一个可用。

    :param bin_names: 要检查的二进制名称列表
    :return: 如果至少有一个二进制文件可用则返回 True
    """
    return any(has_binary(bin_name) for bin_name in bin_names)


def has_env_var(env_name: str) -> bool:
    """
    检查环境变量是否已设置。

    :param env_name: 环境变量名称
    :return: 如果环境变量已设置则返回 True
    """
    return env_name in os.environ and bool(os.environ[env_name].strip())


def get_skill_config(config: Optional[Dict], skill_name: str) -> Optional[Dict]:
    """
    获取技能特定的配置。

    :param config: 全局配置字典
    :param skill_name: 技能名称
    :return: 技能配置或 None
    """
    if not config:
        return None

    skills_config = config.get('skills', {})
    if not isinstance(skills_config, dict):
        return None

    entries = skills_config.get('entries', {})
    if not isinstance(entries, dict):
        return None

    return entries.get(skill_name)


def should_include_skill(
    entry: SkillEntry,
    config: Optional[Dict] = None,
    current_platform: Optional[str] = None,
) -> bool:
    """
    根据依赖条件判断是否应包含某个技能。

    简单规则：如果满足依赖条件，技能自动启用。
    - 有所需的 API 密钥 → 启用
    - 缺少 API 密钥 → 禁用
    - 密钥错误 → 启用但会在运行时失败（LLM 将处理错误）

    :param entry: 要检查的 SkillEntry
    :param config: 配置字典（当前未使用，保留供将来使用）
    :param current_platform: 当前平台（默认：自动检测）
    :return: 如果技能应被包含则返回 True
    """
    metadata = entry.metadata

    # 没有元数据 = 始终包含（无依赖条件）
    if not metadata:
        return True

    # 检查平台要求（在错误的平台上无法工作）
    if metadata.os:
        platform_name = current_platform or resolve_runtime_platform()
        # 映射常见平台名称
        platform_map = {
            'darwin': 'darwin',
            'linux': 'linux',
            'windows': 'win32',
        }
        normalized_platform = platform_map.get(platform_name, platform_name)

        if normalized_platform not in metadata.os:
            return False

    # 如果技能设置了 'always: true'，则忽略其他依赖条件始终包含
    if metadata.always:
        return True

    # 检查依赖条件
    if metadata.requires:
        # 检查所需的二进制文件（必须全部存在）
        required_bins = metadata.requires.get('bins', [])
        if required_bins:
            if not all(has_binary(bin_name) for bin_name in required_bins):
                return False

        # 检查 anyBins（至少有一个存在）
        any_bins = metadata.requires.get('anyBins', [])
        if any_bins:
            if not has_any_binary(any_bins):
                return False

        # 检查环境变量（API 密钥）
        # 所有必需的环境变量都必须已设置
        required_env = metadata.requires.get('env', [])
        if required_env:
            for env_name in required_env:
                if not has_env_var(env_name):
                    return False

        # 检查 anyEnv（至少有一个存在）
        any_env = metadata.requires.get('anyEnv', [])
        if any_env:
            if not any(has_env_var(e) for e in any_env):
                return False

    return True


def get_missing_requirements(
    entry: SkillEntry,
    current_platform: Optional[str] = None,
) -> Dict[str, List[str]]:
    """
    返回技能缺失的依赖条件字典。
    空字典表示所有依赖条件均已满足。

    :param entry: 要检查的 SkillEntry
    :param current_platform: 当前平台（默认：自动检测）
    :return: 字典，如 {"bins": ["curl"], "env": ["API_KEY"]}
    """
    missing: Dict[str, List[str]] = {}
    metadata = entry.metadata

    if not metadata or not metadata.requires:
        return missing

    required_bins = metadata.requires.get('bins', [])
    if required_bins:
        missing_bins = [b for b in required_bins if not has_binary(b)]
        if missing_bins:
            missing['bins'] = missing_bins

    any_bins = metadata.requires.get('anyBins', [])
    if any_bins and not has_any_binary(any_bins):
        missing['anyBins'] = any_bins

    required_env = metadata.requires.get('env', [])
    if required_env:
        missing_env = [e for e in required_env if not has_env_var(e)]
        if missing_env:
            missing['env'] = missing_env

    any_env = metadata.requires.get('anyEnv', [])
    if any_env and not any(has_env_var(e) for e in any_env):
        missing['anyEnv'] = any_env

    return missing


def is_config_path_truthy(config: Dict, path: str) -> bool:
    """
    检查配置路径是否解析为真值。

    :param config: 配置字典
    :param path: 点分隔的路径（例如 'skills.enabled'）
    :return: 如果路径解析为真值则返回 True
    """
    parts = path.split('.')
    current = config

    for part in parts:
        if not isinstance(current, dict):
            return False
        current = current.get(part)
        if current is None:
            return False

    # 检查值是否为真值
    if isinstance(current, bool):
        return current
    if isinstance(current, (int, float)):
        return current != 0
    if isinstance(current, str):
        return bool(current.strip())

    return bool(current)


def resolve_config_path(config: Dict, path: str):
    """
    解析点分隔的配置路径对应的值。

    :param config: 配置字典
    :param path: 点分隔的路径
    :return: 路径对应的值或 None
    """
    parts = path.split('.')
    current = config

    for part in parts:
        if not isinstance(current, dict):
            return None
        current = current.get(part)
        if current is None:
            return None

    return current
