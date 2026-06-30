import json
import re
import time
from pathlib import Path

from config import client, MODEL
from memory.config import MEMORY_DIR, MEMORY_INDEX, MEMORY_TYPES, CONSOLIDATE_THRESHOLD


def _read_text_safe(path: Path) -> str:
    """读取文本文件，依次尝试 UTF-8 → GBK → GB2312 → latin-1。"""
    for enc in ("utf-8", "gbk", "gb2312", "latin-1"):
        try:
            return path.read_text(encoding=enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return path.read_text(encoding="latin-1")  # 兜底，绝不会失败


def extract_text(content) -> str:
    if not isinstance(content, list): return str(content)
    return "\n".join(getattr(b, "text", "") for b in content if getattr(b, "type", None) == "text")


def _parse_frontmatter(text: str) -> tuple[dict, str]:
    """解析 Markdown 文件的 YAML frontmatter，返回 (元数据字典, 正文)。"""
    # 没有 frontmatter 标记则整篇当正文
    if not text.startswith("---"):
        return {}, text
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}, text
    # 逐行解析 key: value
    meta = {}
    for line in parts[1].strip().splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip().strip('"').strip("'")
    return meta, parts[2].strip()


def _rebuild_index():
    """Rebuild MEMORY.md index from all memory files."""
    lines = []
    # 遍历所有的md(memory)文件
    for f in sorted(MEMORY_DIR.glob("*.md")):
        if f.name == "MEMORY.md":
            continue
        raw = _read_text_safe(f)
        # 解析元数据
        meta, body = _parse_frontmatter(raw)
        name = meta.get("name", f.stem)
        desc = meta.get("description", body.split("\n")[0][:80])
        # 添加索引
        lines.append(f"- [{name}]({f.name}) — {desc}")
    # 写入索引文件
    MEMORY_INDEX.write_text("\n".join(lines) + "\n" if lines else "", encoding='utf-8')


# 写入新记忆并自动重建索引
def write_memory_file(name, mem_type, description, body):
    # 生成新的md memory文件
    slug = name.lower().replace(" ", "-")
    filepath = MEMORY_DIR / f"{slug}.md"
    filepath.write_text(
        f"---\nname: {name}\ndescription: {description}\ntype: {mem_type}\n---\n\n{body}\n",
        encoding='utf-8'
    )
    # 重建索引
    _rebuild_index()


# 读取索引文件 memory.md
def read_memory_index() -> str:
    if not MEMORY_INDEX.exists():
        return ""
    text = _read_text_safe(MEMORY_INDEX).strip()
    return text if text else ""


# 读取单个记忆文件
def read_memory_file(filename: str) -> str | None:
    """Read a single memory file's full content."""
    path = MEMORY_DIR / filename
    if not path.exists():
        return None
    return _read_text_safe(path)


def list_memory_files() -> list[dict]:
    """List all memory files with metadata."""
    result = []
    for f in sorted(MEMORY_DIR.glob("*.md")):
        if f.name == "MEMORY.md":
            continue
        raw = _read_text_safe(f)
        meta, body = _parse_frontmatter(raw)
        result.append({
            "filename": f.name,
            "name": meta.get("name", f.stem),
            "description": meta.get("description", ""),
            "type": meta.get("type", "user"),
            "body": body,
        })
    return result


def select_relevant_memories(messages: list, max_items: int = 5) -> list[str]:
    """根据最近对话内容，从记忆库中筛选相关的记忆文件。
    优先用 LLM 做语义匹配，失败时退化为关键词匹配。"""

    # 1. 加载所有记忆文件的元数据
    files = list_memory_files()
    if not files:
        return []

    # 2. 从消息历史中提取最近几轮用户发言，作为匹配上下文
    recent_texts = []
    for msg in reversed(messages):
        if msg.get("role") == "user":
            content = msg.get("content", "")
            # 兼容 content 为列表的情况（如 Anthropic API 返回的 content blocks）
            if isinstance(content, list):
                content = " ".join(
                    str(getattr(b, "text", "")) for b in content
                    if getattr(b, "type", None) == "text"
                )
            if isinstance(content, str):
                recent_texts.append(content)
            if len(recent_texts) >= 3:
                break
    # 截断避免 prompt 过长
    recent = " ".join(reversed(recent_texts))[:2000]

    if not recent.strip():
        return []

    # 3. 构建记忆目录：序号 + 名称 + 描述，供 LLM 选择
    catalog_lines = []
    for i, f in enumerate(files):
        catalog_lines.append(f"{i}: {f['name']} — {f['description']}")
    catalog = "\n".join(catalog_lines)

    # 4. 构造 prompt，让 LLM 返回相关记忆的序号 JSON 数组
    prompt = (
        "Given the recent conversation and the memory catalog below, "
        "select the indices of memories that are clearly relevant. "
        "Return ONLY a JSON array of integers, e.g. [0, 3]. "
        "If none are relevant, return [].\n\n"
        f"Recent conversation:\n{recent}\n\n"
        f"Memory catalog:\n{catalog}"
    )

    # 5. 调用 LLM 做语义匹配
    try:
        response = client.messages.create(
            model=MODEL,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=200,
        )
        text = extract_text(response.content).strip()
        # 从 LLM 返回的文本中提取 JSON 数组（如 [0, 3]）
        match = re.search(r'\[.*?\]', text, re.DOTALL)
        if match:
            indices = json.loads(match.group())
            selected = []
            for idx in indices:
                if isinstance(idx, int) and 0 <= idx < len(files):
                    selected.append(files[idx]["filename"])
                    if len(selected) >= max_items:
                        break
            return selected
    except Exception:
        pass  # LLM 调用失败时静默退化

    # 6. 退化方案：关键词匹配（长度 > 3 的词在记忆名称/描述中查找）
    keywords = [w.lower() for w in recent.split() if len(w) > 3]
    selected = []
    for f in files:
        text = (f["name"] + " " + f["description"]).lower()
        if any(kw in text for kw in keywords):
            selected.append(f["filename"])
            if len(selected) >= max_items:
                break
    return selected

# !
def load_memories(messages: list) -> str:
    """根据最近对话加载相关记忆内容，注入到上下文中。"""
    # 筛选相关记忆文件
    selected_files = select_relevant_memories(messages)
    if not selected_files:
        return ""

    # 将记忆内容包裹在 XML 标签中返回
    parts = ["<relevant_memories>"]
    for filename in selected_files:
        content = read_memory_file(filename)
        if content:
            parts.append(content)
    parts.append("</relevant_memories>")
    return "\n\n".join(parts)


def extract_memories(messages: list):
    """从最近对话中提取新的记忆，每轮结束后执行。"""
    # 1. 取最近 10 条消息，拼成角色标注的对话文本
    dialogue_parts = []
    for msg in messages[-10:]:
        role = msg.get("role", "?")
        content = msg.get("content", "")
        if isinstance(content, list):
            content = " ".join(
                str(getattr(b, "text", "")) for b in content
                if getattr(b, "type", None) == "text"
            )
        if isinstance(content, str) and content.strip():
            dialogue_parts.append(f"{role}: {content}")
    dialogue = "\n".join(dialogue_parts)

    if not dialogue.strip():
        return

    # 2. 列出已有记忆，避免重复提取
    existing = list_memory_files()
    existing_desc = "\n".join(f"- {m['name']}: {m['description']}" for m in existing) if existing else "(none)"

    # 3. 构造 prompt，让 LLM 识别新记忆
    prompt = (
        "Extract user preferences, constraints, or project facts from this dialogue.\n"
        "Return a JSON array. Each item: {name, type, description, body}.\n"
        "- name: short kebab-case identifier (e.g. 'user-preference-tabs')\n"
        "- type: one of 'user' (user preference), 'feedback' (guidance), "
        "'project' (project fact), 'reference' (external pointer)\n"
        "- description: one-line summary for index lookup\n"
        "- body: full detail in markdown\n"
        "If nothing new or already covered by existing memories, return [].\n\n"
        f"Existing memories:\n{existing_desc}\n\n"
        f"Dialogue:\n{dialogue[:4000]}"
    )

    # 4. 调用 LLM 提取记忆
    try:
        response = client.messages.create(
            model=MODEL, messages=[{"role": "user", "content": prompt}], max_tokens=800
        )
        text = extract_text(response.content).strip()
        # 从返回文本中提取 JSON 数组
        match = re.search(r'\[.*\]', text, re.DOTALL)
        if not match:
            return
        items = json.loads(match.group())
        if not items:
            return
        # 5. 将提取到的每一条记忆写入文件
        count = 0
        for mem in items:
            name = mem.get("name", f"memory_{int(time.time())}")
            mem_type = mem.get("type", "user")
            desc = mem.get("description", "")
            body = mem.get("body", "")
            if desc and body:
                write_memory_file(name, mem_type, desc, body)
                count += 1
        if count:
            print(f"\n\033[33m[Memory: extracted {count} new memories]\033[0m")
    except Exception:
        pass  # LLM 调用失败时静默跳过


def consolidate_memories():
    """合并重复/过期的记忆。当记忆文件数 ≥ 阈值时触发。"""
    # 检查是否达到合并阈值
    files = list_memory_files()
    if len(files) < CONSOLIDATE_THRESHOLD:
        return

    # 将所有记忆拼成一份目录，供 LLM 审阅
    catalog = "\n\n".join(
        f"## {f['filename']}\nname: {f['name']}\ndescription: {f['description']}\n{f['body']}"
        for f in files
    )

    # 构造 prompt：要求合并重复、删除过时、总量控制在 30 条以内
    prompt = (
        "Consolidate the following memory files. Rules:\n"
        "1. Merge duplicates into one\n"
        "2. Remove outdated/contradicted memories\n"
        "3. Keep the total under 30 memories\n"
        "4. Preserve important user preferences above all\n"
        "Return a JSON array. Each item: {name, type, description, body}.\n\n"
        f"{catalog[:16000]}"
    )

    try:
        response = client.messages.create(
            model=MODEL, messages=[{"role": "user", "content": prompt}], max_tokens=3000
        )
        text = extract_text(response.content).strip()
        # 从返回文本中提取 JSON 数组
        match = re.search(r'\[.*\]', text, re.DOTALL)
        if not match:
            return
        items = json.loads(match.group())

        # 清空所有旧记忆文件（保留 MEMORY.md 索引文件本身）
        for f in MEMORY_DIR.glob("*.md"):
            if f.name != "MEMORY.md":
                f.unlink()

        # 按 LLM 合并后的结果重新写入
        for mem in items:
            name = mem.get("name", f"memory_{int(time.time())}")
            mem_type = mem.get("type", "user")
            desc = mem.get("description", "")
            body = mem.get("body", "")
            if desc and body:
                write_memory_file(name, mem_type, desc, body)

        print(f"\n\033[33m[Memory: consolidated {len(files)} → {len(items)} memories]\033[0m")
    except Exception:
        pass  # LLM 调用失败时静默跳过
