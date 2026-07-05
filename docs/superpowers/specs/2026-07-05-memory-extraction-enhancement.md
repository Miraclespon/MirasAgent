# 记忆提取增强：CoT + Evaluator + 向量去重

## 概述

对长期记忆的提取流程进行三项改造：CoT 推理链提示词、Evaluator 二次校验、向量语义去重。所有功能通过 config 开关控制，可独立启用/关闭。

## 一、Config 配置

文件：`memory/config.py`，在现有 `MemoryConfig` dataclass 中新增以下字段：

```python
# === CoT 提取 ===
use_cot_extraction: bool = True          # 是否使用 CoT 推理链提示词
cot_steps: tuple[str, ...] = (           # CoT 推理步骤（按顺序执行）
    "事件概括：合并多轮对话中的同一件事",
    "分类匹配：对照四类记忆定义（user/feedback/project/reference）",
    "价值判断：三个月后对后续对话还有指导价值吗？",
    "依据检查：推导出的内容是否在对话中有明确依据？",
)

# === Evaluator 校验 ===
use_evaluator: bool = True               # 是否启用二次 LLM 校验
evaluator_model: str = ""                # Evaluator 专用模型，空=复用主模型

# === 向量去重 ===
use_vector_dedup: bool = True            # 是否启用向量相似度去重
vector_dedup_similarity_threshold: float = 0.85  # 余弦相似度阈值，超过则拦截
vector_dedup_top_k: int = 3              # 同类检索 Top-K 条比较
```

**开关含义：**
- 三个 feature 开关默认全部 `True`，全链路生效
- 用户可单独关闭任一环节
- `vector_dedup_similarity_threshold` 与检索冲突抑制的阈值独立配置

## 二、CoT 提取提示词

### 改造目标

将现有指令式提取提示词改为 **Plan → Execute → Verify** 结构化 CoT 推理链。

### 提示词结构

```
[system]
你是记忆管理员，从即将丢弃的对话中提取值得长期记住的信息。

## 推理流程
在 <thinking> 标签内按以下步骤逐一推理：
1. 事件概括：合并多轮对话中的同一件事，不要逐轮复述
2. 分类匹配：对照四类记忆定义（user/feedback/project/reference），判断归属
3. 价值判断：「三个月后这条信息对后续对话还有指导价值吗？」
   - 纯操作请求、闲聊、临时查找、无结论报错 → 不提取
4. 依据检查：推导出的内容是否在对话中有明确依据？（防止编造和推测）

## 输出格式
先输出 <thinking>，再输出 <output>。两者严格分开。
<thinking>推理过程</thinking>
<output>JSON数组，或"无"</output>

output 中只包含 JSON 数组，字段：
- type: "user" | "feedback" | "project" | "reference"
- name: 文件 slug，如 "proj_tech_stack"
- description: 一行摘要，供索引文件用
- body: 完整内容，markdown 格式
- why: 为什么值得记（必须是实质性理由）

无事返回 "无"

## 四类定义
（保留现有正例 + 反面示例）

## 禁止事项
（保留现有）
```

### 实现方式

- `prompt/memory_prompts.py` 中的 `EXTRACTION_SYSTEM_PROMPT` 常量
- 当 `config.use_cot_extraction=True` 时，在四类定义前插入 `推理流程` 和 `输出格式` section
- 当 `config.use_cot_extraction=False` 时，使用现有提示词（向后兼容）
- 解析时从 `<output>` 标签中提取 JSON，忽略 `<thinking>` 内容

## 三、Evaluator 二次校验

### 定位

Evaluator 是独立的二次 LLM 调用，作为「质量筛子」—— 输入是 CoT 提取的 JSON 列表（不含原始对话），输出 pass/reject 判断，最终取交集。

### 提示词设计

```
[system]
你是记忆审计员，审查提取结果并筛掉不合格的条目。

## 判断标准（逐一审查每条）：
1. why 字段是否有实质性内容？（"用户提过"、"遇到了一个错误" → 不合格）
2. body 是否包含可执行的信息？（"用户想写代码" → 不合格）
3. 三个月后对后续对话有指导价值吗？

## 示例

### pass：
{"type": "project", "name": "proj_tech", "body": "后端用 FastAPI + SQLAlchemy，分层 DDD", "why": "用户明确了技术选型，影响后续所有后端开发决策"}
→ pass — why 是实质性理由

### reject：
{"type": "user", "name": "user_like", "body": "用户想写代码", "why": "用户提过"}
→ reject — why 是废话，body 无信息量

{"type": "project", "name": "proj_err", "body": "登录接口报错了", "why": "遇到了一个错误"}
→ reject — 无结论的报错，没有解决办法

## 输出格式
<output>
{"pass": ["name1", "name2"], "reject": [{"name": "name3", "reason": "why字段是废话"}]}
</output>

## 规则
- "不确定"归入 reject（宁可漏掉，不乱保留）
```

### 取交集逻辑

```python
def evaluator_filter(extracted: list[dict], eval_result: dict) -> list[dict]:
    pass_names = set(eval_result["pass"])
    return [item for item in extracted if item["name"] in pass_names]
```

- 只有 Evaluator 明确 pass 的才保留
- 如果 `use_evaluator=False`，跳过此步骤

## 四、向量去重

### 流程

在 MD5 去重通过后，对每条新记忆依次执行：

1. 用 embedder 对 `body` 文本编码
2. 在该记忆所属类别的 Chroma collection 中检索 Top-K（默认 3 条）
3. 计算 cosine similarity（1 - distance）
4. 如果 max similarity > 阈值（默认 0.85），**丢弃**该记忆（不写文件、不加入 Chroma）

### 和检索冲突抑制的区别

| | 向量去重（写入阶段） | 冲突抑制（检索阶段） |
|---|---|---|
| 目的 | 拦截重复写入 | 打压矛盾条目 |
| 操作 | 直接丢弃 | 降权旧条目，两版都保留 |
| 时机 | 写入前 | 检索后评分阶段 |

两个阈值独立配置。

### 实现位置

`memory/writer.py` 的 `extract_and_write()` 方法中，MD5 去重之后、写文件之前。

## 五、完整流程

```
对话消息（即将被丢弃）
  │
  ▼ CoT Extract (use_cot_extraction)
  │    └ <thinking> + <output> → 解析 JSON 数组
  │
  ▼ Evaluator Filter (use_evaluator)
  │    └ 二次 LLM 调用 → 取交集 → 被筛掉的日志记录
  │
  ▼ MD5 Dedup (现有，始终开启)
  │    └ 逐字重复拦截
  │
  ▼ Vector Dedup (use_vector_dedup)
  │    └ 同类 Chroma 检索 → cosine > threshold → 拦截
  │
  ▼ 写入 .md 文件 + 更新 Chroma + 更新 MEMORY.md
```

## 六、涉及文件

| 文件 | 改动 |
|------|------|
| `memory/config.py` | 新增 7 个配置字段 |
| `prompt/memory_prompts.py` | 新增 CoT 推理链模板 + Evaluator 提示词 |
| `memory/writer.py` | 新增 `_evaluator_filter()` 和 `_vector_dedup()` 方法 |

现有接口和功能不受影响，所有新功能通过 config 开关控制，默认值保证生产安全。
