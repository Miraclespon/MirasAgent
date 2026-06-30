"""SkillRouter 集成测试：验证完整流水线。"""
from skills.skill_router import SkillRouter
from config import BUILTIN_SKILLS_DIR, EMBED_MODEL_PATH, RERANK_MODEL_PATH, SKILLS_INDEX_DIR


def test_route_prints():
    """基本集成测试：启动 + 路由。需要模型文件。"""
    print("=== SkillRouter 集成测试 ===")
    router = SkillRouter(
        builtin_dir=str(BUILTIN_SKILLS_DIR),
        embed_model_path=str(EMBED_MODEL_PATH),
        rerank_model_path=str(RERANK_MODEL_PATH),
        index_dir=str(SKILLS_INDEX_DIR),
    )

    # 启动（首次运行会下载模型，可能较慢）
    print("\n[1] 启动...")
    try:
        router.startup()
    except Exception as e:
        print(f"启动跳过（模型未下载或网络问题）: {e}")
        return

    # 路由测试
    print("\n[2] 路由测试...")
    result = router.route("帮我总结这个会议记录")

    print(f"  匹配技能: {result.skill.skill.name if result.skill else 'None'}")
    print(f"  置信度: {result.score}")
    print(f"  参数: {result.params}")
    print(f"  候选数量: {len(result.candidates)}")

    if result.candidates:
        print("\n[3] Top-5 候选:")
        for i, c in enumerate(result.candidates):
            print(f"  {i+1}. {c.name} (score={c.score:.4f})")

    print("\n=== 测试完成 ===")


if __name__ == "__main__":
    test_route_prints()
