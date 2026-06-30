"""
技能文本格式化：struct 格式文本构造、reranker prompt 构造。
"""

def format_skill_struct(name: str, description: str, body: str, body_max: int = 8000) -> str:
    """将技能格式化为 struct XML 片段，供 Embedding 编码使用。"""
    desc = (description or "")[:500]
    body = (body or "")[:body_max]
    return (
        f"<Skill>\n"
        f"<Name>:{name}</Name>\n"
        f"<Description>:{desc}</Description>\n"
        f"<Body>:{body}</Body>\n"
        f"</Skill>"
    )


QUERY_INSTRUCTION = (
    "Instruct: Given a coding task description, retrieve the most relevant "
    "skill document that would help an agent complete the task\nQuery:"
)

RERANK_INSTRUCTION = (
    "Given a coding task description, judge whether the skill document "
    "is relevant and useful for completing the task"
)


def format_query(query: str, max_len: int = 1500) -> str:
    """格式化查询文本，加 Instruct 前缀。"""
    return f"{QUERY_INSTRUCTION}{query[:max_len]}"


def format_rerank_prompt(query: str, name: str, description: str,
                         body: str, desc_max: int = 500,
                         body_max: int = 2000) -> str:
    """构造 Reranker 的 struct 格式 prompt。"""
    desc = (description or "")[:desc_max]
    body = (body or "")[:body_max]
    return (
        f"<Instruct>: {RERANK_INSTRUCTION}\n\n"
        f"<Query>: {query}\n\n"
        f"<Skill>:\n"
        f"<Name>: {name}\n"
        f"<Description>: {desc}\n"
        f"<Body>: {body}"
    )
