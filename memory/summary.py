"""L3 摘要 — LLM 摘要生成。

build_compact_instruction  构造 9 段摘要提示词
summarize                  调用 LLM 生成摘要并解析 <summary>
fallback_summary           LLM 失败时拼接用户文字作为退化方案
"""

import json
from model.llm import client, MODEL


def build_compact_instruction() -> str:
    """Return the L3 compact system instruction requiring <analysis>/<summary> format."""
    return (
        "CRITICAL: Text-only response. You MUST NOT call any tools.\n"
        "- Do NOT use Read, Bash, Grep, Glob, Edit, Write, or any other tool.\n"
        "- You already have all the context you need in the conversation above.\n"
        "- A tool call will be rejected and will waste your ONLY attempt — you will fail the task.\n"
        "- Your ENTIRE response must be plain text: one <analysis> block followed by one <summary> block.\n"
        "\n"
        "Your task is to create a detailed summary of the conversation so far, paying close attention to "
        "the user's explicit requests and your previous actions. This summary must thoroughly capture "
        "technical details, code patterns, and architectural decisions so that development work can "
        "continue without losing context.\n"
        "\n"
        "Before providing the final summary, wrap your analysis in <analysis> tags to organize your "
        "thoughts and ensure all necessary points are covered. In your analysis:\n"
        "Go through each message and section of the conversation in chronological order. "
        "For each part, thoroughly identify:\n"
        "- The user's explicit requests and intent\n"
        "- Your approach to addressing the user's requests\n"
        "- Key decisions, technical concepts, and code patterns\n"
        "- Specific details such as: file names, complete code snippets, function signatures, file edits\n"
        "- Errors you encountered and how you fixed them\n"
        "- Pay special attention to specific user feedback, especially when the user told you to do "
        "something differently.\n"
        "- Note any security-related instructions or constraints stated by the user (e.g., sensitive files "
        "or data to avoid, actions that must not be taken, credential or secret handling rules). These "
        "MUST be preserved verbatim in the summary so they remain applicable after compaction.\n"
        "\n"
        "After completing your analysis, produce a <summary> block strictly organized into the following "
        "9 sections. Do not omit any section — write \"None\" for sections with no content:\n"
        "\n"
        "## 1. Request Intent\n"
        "[What did the user originally want to accomplish? List all explicit requirements and goals.]\n"
        "\n"
        "## 2. Technical Architecture\n"
        "[Tech stack involved, architectural decisions, design patterns. API endpoints, library versions, "
        "file structure changes.]\n"
        "\n"
        "## 3. Files and Code\n"
        "[List ALL files created, modified, or read with their paths. Include key code snippets, function "
        "signatures, class definitions. Use + and - to mark additions/deletions in file edits.]\n"
        "\n"
        "## 4. Errors and Fixes\n"
        "[List every error in chronological order: error message -> root cause -> how it was fixed. "
        "Include attempts that were rejected.]\n"
        "\n"
        "## 5. Resolved Issues\n"
        "[One sentence per issue: what was the problem -> how it was resolved.]\n"
        "\n"
        "## 6. All User Messages (VERBATIM)\n"
        "[IMPORTANT: List every user message in this conversation VERBATIM. Do NOT paraphrase, "
        "do NOT omit, do NOT translate. Preserve the exact original wording. Each message on a new "
        "line starting with \"- \". This section is critical — if user messages are altered, the "
        "compacted context will be corrupted.]\n"
        "\n"
        "## 7. Pending TODOs\n"
        "[Tasks not yet completed, unresolved issues, follow-up plans mentioned by the user.]\n"
        "\n"
        "## 8. Current Work\n"
        "[The specific task currently in progress, the most recently completed operation, the files "
        "currently being worked on.]\n"
        "\n"
        "## 9. Next Steps\n"
        "[What should be done next. MUST include a DIRECT QUOTE of the user's most recent message "
        "in the format: \"The user last said: '...'\". This exact quote ensures the next turn has "
        "precise context of where the conversation left off.]"
    )


def _parse_summary(full_text: str) -> str:
    """Extract <summary> content, discarding <analysis>."""
    if "<summary>" in full_text and "</summary>" in full_text:
        start = full_text.index("<summary>") + len("<summary>")
        end = full_text.index("</summary>", start)
        return full_text[start:end].strip()
    if "</analysis>" in full_text:
        return full_text[full_text.index("</analysis>") + len("</analysis>"):].strip()
    return full_text


def summarize(messages_to_summarize: list, max_chars=80_000) -> str:
    """Send messages to LLM for summarization. Returns the parsed <summary> text."""
    conversation = json.dumps(messages_to_summarize, default=str)[:max_chars]
    instruction = build_compact_instruction()
    prompt = instruction + "\n\n--- Conversation History ---\n" + conversation

    response = client.messages.create(
        model=MODEL,
        messages=[{"role": "user", "content": prompt}],
        max_tokens=4000,
    )

    full_text = "\n".join(
        getattr(block, "text", "")
        for block in response.content
        if getattr(block, "type", None) == "text"
    ).strip() or "(empty summary)"

    return _parse_summary(full_text)


def fallback_summary(messages_to_summarize: list) -> str:
    """Degraded summary: concatenate user texts when LLM is unavailable."""
    user_texts = []
    for msg in messages_to_summarize:
        if msg.get("role") != "user":
            continue
        content = msg.get("content", [])
        if not isinstance(content, list):
            continue
        for block in content:
            if isinstance(block, dict) and block.get("type") == "text":
                text = block.get("text", "")
                if text and len(text) > 5:
                    user_texts.append(text)
                    break
    return "User messages: " + "; ".join(user_texts[:20]) if user_texts else "(no user messages)"
