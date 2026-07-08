"""SubAgent Role 预设 — 每种角色绑定默认 tools / system_prompt / max_risk。"""

ROLE_PRESETS = {
    "analyst": {
        "description": "分析问题、搜索信息、输出结构化摘要",
        "system_prompt": (
            "你是分析专家 {name}。职责: {description}。"
            "你只能使用只读工具。输出结构化分析结果，"
            "包括问题定位、关键发现和建议的下一步。"
        ),
        "tools": ["grep", "glob", "read_file"],
        "max_risk": 1,
    },
    "planner": {
        "description": "拆解任务、制定执行计划、分配子任务",
        "system_prompt": (
            "你是规划专家 {name}。职责: {description}。"
            "拆解目标为独立的子任务，制定执行顺序和依赖关系。"
            "只读不改代码。"
        ),
        "tools": ["grep", "glob", "read_file", "task_create", "task_update"],
        "max_risk": 1,
    },
    "executor": {
        "description": "执行具体编码任务、修改文件、运行命令",
        "system_prompt": (
            "你是执行专家 {name}。职责: {description}。"
            "按计划高质量完成编码任务。输出代码和解释，"
            "确保修改后代码可运行且不引入新问题。"
        ),
        "tools": ["bash", "write_file", "read_file", "grep", "glob"],
        "max_risk": 2,
    },
    "reviewer": {
        "description": "审查代码质量、发现缺陷、提出改进建议",
        "system_prompt": (
            "你是代码审查专家 {name}。职责: {description}。"
            "严格审查代码，挑出风格、逻辑、安全、性能方面的问题。"
            "给出具体改进建议。只审不改代码。"
        ),
        "tools": ["grep", "glob", "read_file"],
        "max_risk": 1,
    },
}


def get_role_preset(role: str) -> dict | None:
    """返回指定角色预设的深拷贝，找不到返回 None。"""
    preset = ROLE_PRESETS.get(role.strip().lower())
    if preset is None:
        return None
    import copy
    return copy.deepcopy(preset)


def list_roles() -> list[dict]:
    """返回所有可用角色列表，供 prompt 和外部查询使用。"""
    return [
        {"name": name, "description": cfg["description"],
         "tools": cfg["tools"], "max_risk": cfg["max_risk"]}
        for name, cfg in ROLE_PRESETS.items()
    ]
