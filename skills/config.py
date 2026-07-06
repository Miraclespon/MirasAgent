"""技能路由配置。"""

# 技能数量低于此值时不启动 SkillRouter，直接全量注入 prompt
SKILL_ROUTER_MIN_COUNT = 20

# 非活跃技能占比超过此阈值时触发硬删除（物理移除向量），默认 30%
SKILL_INACTIVE_CLEANUP_THRESHOLD = 0.4
