"""风险等级升降级规则引擎。"""

from collections import namedtuple
from config import WORKDIR

RiskRule = namedtuple("RiskRule", ["tools", "condition", "delta", "reason"])

RISK_RULES: list[RiskRule] = [
    # ═══ 升级规则 ═══

    # 1. 作用域逃逸 — 所有工具
    RiskRule(
        tools=["*"],
        condition=lambda tool_name, args: _check_escape(tool_name, args),
        delta=+1,
        reason="作用域逃逸",
    ),

    # 2. 危险命令 — bash
    RiskRule(
        tools=["bash"],
        condition=lambda tool_name, args: _match_any(args.get("command", ""), [
            "rm ", "rmdir ", "del ", "sudo", "mkfs", "dd if=", "chmod",
            "> /dev/", "> /etc/", "> /proc/",
        ]),
        delta=+1,
        reason="危险命令",
    ),

    # 3. 代码执行 — bash
    RiskRule(
        tools=["bash"],
        condition=lambda tool_name, args: _match_any(args.get("command", ""), [
            "python", "python3", "pytest", "node", "npm ", "npx ", "cargo",
            "go ", "rustc", "javac", "java ", "ruby", "perl", "php",
            "bash ", "sh ", "zsh", "fish", "pwsh", "powershell",
        ]),
        delta=+1,
        reason="代码执行",
    ),

    # 4. 外部交互 — bash
    RiskRule(
        tools=["bash"],
        condition=lambda tool_name, args: _match_any(args.get("command", ""), [
            "curl", "wget", "pip", "pip3", "npm install", "cargo install",
            "apt-get", "apt ", "yum ", "brew",
        ]),
        delta=+1,
        reason="外部交互",
    ),

    # 5. 容器/系统控制 — bash
    RiskRule(
        tools=["bash"],
        condition=lambda tool_name, args: _match_any(args.get("command", ""), [
            "docker", "kubectl", "systemctl", "service ",
        ]),
        delta=+1,
        reason="容器/系统控制",
    ),

    # ═══ 降级规则 ═══

    # 1. 纯观测命令 — bash
    RiskRule(
        tools=["bash"],
        condition=lambda tool_name, args: _check_safe_observation(args.get("command", "")),
        delta=-1,
        reason="纯观测命令",
    ),

    # 2. 受限子代理 — subagent, spawn_teammate
    RiskRule(
        tools=["subagent", "spawn_teammate"],
        condition=lambda tool_name, args: _check_readonly_whitelist(args),
        delta=-1,
        reason="只读子代理",
    ),
]


# ═══ 条件函数 ═══

def _match_any(command: str, keywords: list[str]) -> bool:
    return any(kw in command for kw in keywords)


def _check_escape(tool_name: str, args: dict) -> bool:
    """检查文件路径或命令参数是否逃逸工作区。"""
    path = args.get("path", args.get("file_path", ""))
    if path:
        try:
            p = (WORKDIR / path).resolve()
            if not p.is_relative_to(WORKDIR):
                return True
        except (ValueError, OSError):
            return True
    return False


def _check_safe_observation(command: str) -> bool:
    """检查是否为纯观测命令。只匹配明确的只读模式。"""
    import re

    # 纯报告/信息命令（不执行代码、不改文件、不改系统）
    SAFE_PATTERNS = [
        r"^(ls|dir)\b",
        r"^(pwd)\b",
        r"^(echo)\s+",           # echo 只打印，不执行
        r"^(cat|head|tail|wc)\s+",
        r"^(which|where|type|whoami|date|env|printenv)\b",
        r"^(git\s+(status|log|diff|branch|show|blame|stash\s+list))\b",
        r"^(find\s+\.\s+-name\b)(?!.*-exec)",   # find -name 但没有 -exec
    ]
    for pat in SAFE_PATTERNS:
        if re.search(pat, command):
            return True
    return False


def _check_readonly_whitelist(args: dict) -> bool:
    """检查子代理工具白名单是否全为 L1（只读）工具。"""
    L1_TOOLS = {"read_file", "glob", "grep", "list_tasks", "get_task", "list_teammates"}
    whitelist = args.get("allowed_tools", args.get("tools", []))
    if not whitelist:
        return False
    return set(whitelist).issubset(L1_TOOLS)


# ═══ 核心函数 ═══

def resolve_risk(tool_name: str, base_level: int, args: dict) -> int:
    """遍历规则库，计算最终风险等级。返回 1-4 之间的值。"""
    level = base_level
    for rule in RISK_RULES:
        if tool_name in rule.tools or "*" in rule.tools:
            try:
                if rule.condition(tool_name, args):
                    level += rule.delta
            except Exception:
                pass  # 规则条件异常时跳过该规则，不改变等级
    return max(1, min(4, level))
