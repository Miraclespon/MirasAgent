"""
SkillRouter 完整流水线测试。

演示：两个相似技能 (code-review vs security-review) 的检索、重排、参数提取全过程。
支持远程 / 本地 / LLM 三种后端。
"""

import sys
import io

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from config import (
    BUILTIN_SKILLS_DIR, SKILLS_INDEX_DIR,
    EMBED_API_URL, EMBED_API_KEY, EMBED_MODEL_NAME,
    EMBED_BACKEND, EMBED_API_FORMAT, EMBED_MODEL_PATH,
    RERANK_API_URL, RERANK_API_KEY, RERANK_MODEL_NAME, RERANK_BACKEND,
    RERANK_MODEL_PATH,
    client, MODEL,
)
from skills.skill_router import SkillRouter
from model.embedders import RemoteEmbedder
from model.rerankers import RemoteReranker, LLMReranker
from skills.skill_encoder import LocalEmbedder
from skills.skill_reranker import LocalReranker


def hr(title):
    print(f"\n{'='*60}")
    print(f"  {title}")
    print(f"{'='*60}")


def main():
    hr("SkillRouter 完整流水线测试")

    # ── 步骤 1: 创建后端 ──
    hr("步骤 1: 初始化后端")

    # Embedding
    if EMBED_BACKEND == "remote":
        print(f"  [Embedding] 远程 API")
        print(f"    URL:   {EMBED_API_URL}")
        print(f"    Model: {EMBED_MODEL_NAME}")
        embedder = RemoteEmbedder(
            api_url=EMBED_API_URL,
            api_key=EMBED_API_KEY,
            model_name=EMBED_MODEL_NAME,
            api_format=EMBED_API_FORMAT,
        )
    else:
        print(f"  [Embedding] 本地模型: {EMBED_MODEL_PATH}")
        embedder = LocalEmbedder(str(EMBED_MODEL_PATH))

    # Reranker
    if RERANK_BACKEND == "remote":
        print(f"  [Reranker] 远程 API")
        print(f"    URL:   {RERANK_API_URL}")
        print(f"    Model: {RERANK_MODEL_NAME}")
        reranker = RemoteReranker(
            api_url=RERANK_API_URL,
            api_key=RERANK_API_KEY,
            model_name=RERANK_MODEL_NAME,
        )
    elif RERANK_BACKEND == "llm":
        print(f"  [Reranker] Agent LLM")
        print(f"    Model: {MODEL}")
        def llm_call(prompt):
            resp = client.messages.create(
                model=MODEL, max_tokens=1024,
                messages=[{"role": "user", "content": prompt}],
            )
            return resp.content[0].text
        reranker = LLMReranker(llm_call)
    else:
        print(f"  [Reranker] 本地模型: {RERANK_MODEL_PATH}")
        reranker = LocalReranker(str(RERANK_MODEL_PATH))

    # ── 步骤 2: 构造 SkillRouter ──
    hr("步骤 2: 初始化 SkillRouter")
    router = SkillRouter(
        embedder=embedder,
        reranker=reranker,
        builtin_dir=str(BUILTIN_SKILLS_DIR),
        index_dir=str(SKILLS_INDEX_DIR),
    )
    print("  SkillRouter 已创建")

    # ── 步骤 3: 启动 ──
    hr("步骤 3: 启动 — 加载技能 + 同步索引")
    router.startup()
    print(f"\n  已加载 {len(router._skill_map)} 个技能:")
    for sid, entry in router._skill_map.items():
        skill = entry.skill
        print(f"    [{sid}]  {skill.name}  |  {(skill.description or '')[:50]}")

    # ── 步骤 4: 测试查询 1 ──
    hr("步骤 4: Query 1 → 代码审查")
    q1 = "帮我审查这个 PR 的代码质量，有没有 bug 和性能问题"
    print(f"  Query: \"{q1}\"")
    print(f"  预期: code-review 排第一")
    print(f"\n  执行 route()...")
    r1 = router.route(q1)
    print(f"\n  最佳匹配: {r1.skill.skill.name if r1.skill else 'None'}")
    print(f"  置信度:   {r1.score:.4f}")
    for i, c in enumerate(r1.candidates):
        print(f"  {i+1}. {c.name:20s} score={c.score:+.4f}")

    # ── 步骤 5: 测试查询 2 ──
    hr("步骤 5: Query 2 → 安全审查")
    q2 = "检查登录接口有没有 SQL 注入和 XSS 安全漏洞"
    print(f"  Query: \"{q2}\"")
    print(f"  预期: security-review 排第一")
    print(f"\n  执行 route()...")
    r2 = router.route(q2)
    print(f"\n  最佳匹配: {r2.skill.skill.name if r2.skill else 'None'}")
    print(f"  置信度:   {r2.score:.4f}")
    for i, c in enumerate(r2.candidates):
        print(f"  {i+1}. {c.name:20s} score={c.score:+.4f}")

    # ── 总结 ──
    hr("测试结论")
    h1 = r1.candidates[0].name if r1.candidates else "?"
    h2 = r2.candidates[0].name if r2.candidates else "?"
    if h1 == "code-review" and h2 == "security-review":
        print("  [OK] 两个查询均正确路由！")
    else:
        print(f"  [结果] Q1→{h1}  Q2→{h2}")
    print(f"  Q1 rank: {' > '.join(c.name for c in r1.candidates)}")
    print(f"  Q2 rank: {' > '.join(c.name for c in r2.candidates)}")


if __name__ == "__main__":
    main()
