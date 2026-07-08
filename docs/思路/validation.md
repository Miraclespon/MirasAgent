# SKILL-ROUTER

数据集地址：[zhengyanzhao1997/SkillRouter: SkillRouter: Retrieve-and-Rerank Skill Selection for LLM Agents at Scale](https://github.com/zhengyanzhao1997/SkillRouter)

向量检索

```
Pool: 800 skills | Tasks: 85 queries | Errors: 0
─────────────────────────────────────────────────
Hit@1:  75.9%
Hit@3:  84.7%
Hit@5:  87.1%
MRR:    0.786
```

- **Hit@1 = 75.9%** — 100 次查询里，约 73 次正确的 skill 排在检索结果的第一位。这意味着 73% 的情况下用户问完问题，路由器直接命中，不需要翻第二页。
- **Hit@3 = 84.7%** — 正确 skill 在前 3 名里。路由器的 skill 列表通常只展示前 3 个给用户选，所以这个值可以理解为"用户不需要手动翻去找"的概率。
- **Hit@5 = 87.1%** — 基本覆盖了绝大部分情况，只有约 13% 的查询完全跑偏。

**MRR (Mean Reciprocal Rank) = 0.786** — 平均倒数排名。每一条查询的得分是 `1/排名`（排第 1 得 1 分，排第 3 得 0.33 分），所有查询取平均。0.786 意味着平均排名在 1.27 左右 —— 绝大多数命中都在前 1-2 位。

# Tool Calling

- BFCL数据集

```
Query: 100 
────────────────────────────────────
Accuracy: 98%
```



# 记忆检索

```
1. 生成测试记忆
   └─ LLM 生成 100 条模拟记忆（user/project/feedback/reference 各 25 条）
      └─ 每条有 name + body（具体细节，用于区分相似条目）

2. 生成测试查询
   └─ 对每条记忆，让 LLM 生成 2 条用户查询
      └─ 要求："用户会对助手说什么话，才会触发这条记忆"
      └─ 例如记忆是"prefers-react"，查询是"我该用哪个前端框架？"

3. 注入 Chroma
   └─ 用你的 RemoteEmbedder（DashScope text-embedding-v4）编码 body
   └─ 存到独立的 Chroma collection（不污染生产数据）

4. 跑检索
   └─ 每条查询：编码 → Chroma 检索 top-5 → 看正确答案排第几

5. 算指标
   └─ Hit@1 = 第 1 位命中的比例
   └─ MRR   = 平均倒数排名
```

结果：@Hit5 97%
