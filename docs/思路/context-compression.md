# 上下文压缩系统改造设计

将 `compact.py` 中的扁平四级压缩重写为 `memory/` 下的模块化系统，借鉴 CowAgent 的"裁剪旧轮次→LLM摘要→注入保留消息前"模式，加入结构化轻量压缩。

## 改造目标

1. `compact.py` 逻辑迁入 `memory/`，`compact.py` 变为薄包装（`from memory import ...`），旧代码无需改 import 路径
2. L1 保留，L2 删除，L3 升级为 CowAgent 式 `compress_turn_to_text_only`，L4 重写为 `trim_summarize_inject`
3. 四条触发路径：手动 compact 工具、轮数>30、token>80%窗口、API溢出应急
4. 为未来扩展保留接口（长期记忆归档、蒸馏、检索）

---

## 文件结构

```
之前:
  compact.py                          # L1-L4 全在此（406行）
  prompt/compact_prompt.py            # L4 的压缩提示词
  memory/__init__.py                  # 空文件

之后:
  memory/
    __init__.py                       # 公开API：ContextCompressor, compress, compact_history
    compressor.py                     # 核心协调器：压缩管道 + 触发判断
    summarizer.py                     # LLM摘要生成（融合原 compact_prompt 的逻辑）
    trimmer.py                        # 消息裁剪工具：L1预算、L2轻量压缩、溢出裁剪
    config.py                         # 压缩阈值常量
  compact.py                          # 薄包装，从 memory 重导出（向后兼容）
  prompt/compact_prompt.py            # 删除——逻辑迁入 memory/summarizer.py
```

### 文件职责

| 文件 | 职责 | 依赖 |
|---|---|---|
| `memory/config.py` | 阈值常量：`MAX_TURNS`、`TOKEN_RATIO`、`KEEP_RECENT`、`MAX_TOOL_RESULTS` | 根 `config.py` |
| `memory/trimmer.py` | 纯字符串操作：L1预算控制、L2轻量压缩、溢出应急裁剪 | 无外部依赖 |
| `memory/summarizer.py` | LLM摘要：构建提示词、调用模型、解析 `<summary>` 标签 | `model.llm.client` |
| `memory/compressor.py` | 核心协调器：接收消息列表 → 执行管道 → 返回压缩后消息 | `trimmer`, `summarizer`, `config` |
| `memory/__init__.py` | 导出 `ContextCompressor`、`compress`、`compact_history` | 所有子模块 |
| `compact.py` | `from memory import ...` 重导出，旧代码 import 不变 | `memory` |

---

## 压缩层级总览

### 新旧对比

```
之前（四级）                           之后（三级 + 应急）

L1: tool_result_budget       ─保留──→  L1: tool_result_budget
    单消息工具输出预算                      无任何改动

L2: snip_compact             ─删除──→  [移除——被L3吸收]
    消息>50条切头尾                        裁剪和摘要在L3一起做

L3: micro_compact            ─升级──→  L2: compress_turn_to_text_only
    老tool_result替换占位符                 每轮剥离工具链，只留user+assistant文本

L4: compact_history          ─重写──→  L3: trim_summarize_inject
    全量压成1条摘要                         裁剪旧轮次→LLM摘要→注入保留消息前

应急: reactive_compact        ─保留──→  应急: reactive_compact
    API溢出后激进压缩                      保留最近5轮+摘要，最多重试3次
```

### 每轮循环的执行顺序

```
agent_loop 每一轮:

  ① L1: tool_result_budget(messages)
      │  每轮必跑。只检查最新一条user消息的工具输出总大小。
      │
  ② 判断: 全部历史中 tool_result 总数 > 20 条?
      │  是 → L2: compress_turns(messages)
      │       轻量压缩，不调LLM。把已完成的轮次内部工具链剥离。
      │
  ③ 判断: 轮数 > 30 或 token数 > 窗口80% 或 compact工具被调用?
      │  是 → L3: trim_summarize_inject(messages)
      │       重量压缩，调LLM。裁剪旧轮次→生成摘要→注入保留消息前。
      │
  ④ 如果 API 返回 prompt_too_long 错误:
      → 应急: reactive_compact(messages)
        极端压缩，调LLM。保留最近5轮+摘要，清掉其他所有。
```

---

## 核心概念：什么是"轮"

在理解各级压缩之前，需要先明确"轮"的定义——这是整个系统的切分单位。

```
一轮对话 = 1条 user 消息 + 该 user 消息触发的完整 assistant 回复链

例——下面这8条消息构成了"一轮":

  消息1:  User:    "auth.py的login有bug，空密码崩溃"
  消息2:  Assistant: tool_use(Read auth.py)              ← 开始处理
  消息3:  User:    tool_result("def login(password)...")
  消息4:  Assistant: tool_use(Edit auth.py)
  消息5:  User:    tool_result("Edited auth.py")
  消息6:  Assistant: tool_use(Bash "python test_auth.py")
  消息7:  User:    tool_result("3 tests passed")
  消息8:  Assistant: "已修复：添加了空密码检查，3个测试通过"     ← 处理结束

一轮的开始: 无 tool_result 的 user 消息
一轮的中间: assistant(tool_use) ↔ user(tool_result) 交替
一轮的结束: assistant 文本回复（或 stop_reason != "tool_use"）
```

规则：
- 连续多个 `assistant(tool_use)` 之间可以有 `user(tool_result)`，都算同一轮
- `assistant` 的消息的 `stop_reason == "tool_use"` → 轮未结束，继续
- `assistant` 的消息的 `stop_reason == "end_turn"` → 轮结束
- 只有完成的轮（assistant 已停止调工具）才能被压缩。当前正在进行中的轮不碰。

---

## L1: tool_result_budget —— 单条消息的工具输出预算控制

### 解决的问题

LLM 在一轮中可以连续调用多个工具。比如一次调用 5 个 Read 工具，5 个 tool_result 加起来可能有 500KB。如果在下一轮 API 请求中把这 500KB 原样发回去，直接吃掉大量上下文。L1 的目标就是**在这些 tool_result 被发送给 LLM 之前，把最大的输出先落盘**。

### 详细算法

```
输入: messages 列表
输出: messages 列表（可能原地修改了最新一条user消息中的tool_result）

步骤:
1. 找到 messages 的最后一条消息
2. 如果该消息的 role != "user" → 不处理，返回
3. 如果该消息的 content 不是列表 → 不处理，返回
4. 找出该消息中所有 type == "tool_result" 的 block
5. 计算这些 block 的 content 总大小（以字符数或字节数计）
6. 如果总大小 ≤ 200KB → 不处理，返回
7. 将这些 block 按 content 大小从大到小排序
8. 从最大的开始，逐个落盘:
   a. 将 content 写入 .task_outputs/tool-results/{tool_use_id}.txt
   b. 将原 content 替换为:
        "<persisted-output>\n"
        "Full output: {文件路径}\n"
        "Preview:\n{前2000个字符}\n"
        "</persisted-output>"
   c. 重新计算剩余 block 的总大小
   d. 如果总大小 ≤ 200KB → 停止
   e. 如果总大小仍然 > 200KB → 继续处理下一个最大的
9. 如果 block 的 content 已经很小（≤ 30KB），跳过——不值得落盘
10. 返回 messages
```

### 具体例子

```
压缩前——最新一条user消息包含3个tool_result:

User:
  [tool_result id=abc] "某个很短的输出"                           ← 1KB
  [tool_result id=def] "一个巨长的日志输出...(200KB)..."           ← 200KB
  [tool_result id=ghi] "另一个很长的构建输出...(150KB)..."          ← 150KB

总大小 = 351KB > 200KB → 触发L1

处理:
  1. 按大小排序: [def:200KB, ghi:150KB, abc:1KB]
  2. def(200KB) 最大 → 落盘到 .task_outputs/tool-results/def.txt
     替换为 <persisted-output> 标记 + 前2000字符预览
     剩余: ghi(150KB) + abc(1KB) + 标记(~3KB) = 154KB ≤ 200KB → 停止

压缩后:

User:
  [tool_result id=abc] "某个很短的输出"                           ← 不变
  [tool_result id=def] "<persisted-output>\nFull output: ..."     ← 变成标记
  [tool_result id=ghi] "另一个很长的构建输出...(150KB)..."          ← 不变
```

### 关键参数

| 参数 | 默认值 | 说明 |
|---|---|---|
| 预算上限 | 200KB | 最新一条消息中 tool_result 的总大小上限 |
| 落盘阈值 | 30KB | 小于此值的 tool_result 不值得落盘，跳过 |
| 预览长度 | 2000字符 | 替换标记中保留的内容预览长度 |

### 设计理由

- **只看最新一条消息**而不是全部历史。因为最新消息在下一轮请求中会被完整发送，而更早的历史消息由 L2/L3 处理。各管各的，职责不重叠。
- **按大小排序后从最大的开始处理**。这样用最少的落盘次数达到预算控制，减少文件 I/O。
- **保留预览**。LLM 看到前 2000 字符可以判断需不需要用 read_file 读取完整内容——很多时候前 2000 字符已经有足够的信息了。
- **不调 LLM**。纯字符串操作，可以每轮都跑，不影响延迟。

---

## L2: compress_turn_to_text_only —— 轮内工具链剥离

### 解决的问题

L1 管的是"最新一条消息里的工具输出太大"。但更长尾的问题是：**历史中有大量已完成的轮次，每轮的工具调用链（Read→Edit→Bash→结果验证）占据了大量消息，而这些过程的"中间态"在新的上下文中已经不需要了。** LLM 只需要知道"用户问了什么 + 最终结果是什么"，不需要看到中间编辑的每一步。

比如 20 轮前用户让你修了一个 bug，你当时调了 Read→Edit→Bash→再 Edit→再 Bash 一共 6 次工具调用。这些调用和返回结果现在占着大量上下文空间，但 LLM 只需要知道"修了 auth.py 的空密码问题"就够了——如果想看具体怎么修的，它可以重新读文件。

### 详细算法

```
输入: messages 列表
输出: messages 列表（已完成轮次的内部工具链被剥离）

步骤:
1. 统计整个 messages 中的 tool_result 数量
2. 如果 ≤ 20 条 → 不处理，返回
3. 将 messages 按"轮"分组:
   a. 遍历 messages，从第一条无 tool_result 的 user 消息开始新的一轮
   b. 该轮包含: 这条 user + 后续所有 assistant(tool_use) + user(tool_result)
      + 最终的 assistant 文本回复
   c. 当遇到下一条无 tool_result 的 user 消息时 → 新的一轮开始
   d. 最后一条消息如果属于未完成的轮（assistant 还在调工具）→ 标记为"当前轮"
4. 对于每一轮（跳过当前轮）:
   a. 找到本轮的:
      - 第一条 user 消息: role=="user" 且 content 中有 text 块（非 tool_result）
      - 最后一条 assistant 消息: role=="assistant" 且 stop_reason != "tool_use"
   b. 删除本轮中除了这两条之外的所有消息
   c. 如果找不到有效的 user 文本（从第二轮开始常有这种情况——第二轮的第一条
      user 消息就是 tool_result），则保留原样不压缩这一轮
5. 返回 messages
```

### 一轮压缩的例子

```
压缩前——一轮完整的"修bug"对话（8条消息）:

  消息1: User(role=user):
           content=[{type:text, text:"auth.py的login有bug，空密码崩溃"}]

  消息2: Assistant(role=assistant, stop_reason=tool_use):
           content=[{type:tool_use, name:Read, input:{path:"auth.py"}}]

  消息3: User(role=user):
           content=[{type:tool_result, tool_use_id:..., content:"def login(password):\n  if password == 'admin':\n    return True\n  return False"}]

  消息4: Assistant(role=assistant, stop_reason=tool_use):
           content=[{type:tool_use, name:Edit, input:{path:"auth.py", old_text:"if password == 'admin':\n    return True", new_text:"if not password:\n    raise ValueError('密码不能为空')"}}]

  消息5: User(role=user):
           content=[{type:tool_result, tool_use_id:..., content:"Edited auth.py"}]

  消息6: Assistant(role=assistant, stop_reason=tool_use):
           content=[{type:tool_use, name:Bash, input:{command:"python -m pytest test_auth.py -v"}}]

  消息7: User(role=user):
           content=[{type:tool_result, tool_use_id:..., content:"test_login_empty_password PASSED\ntest_login_valid PASSED\n2 passed"}]

  消息8: Assistant(role=assistant, stop_reason=end_turn):
           content=[{type:text, text:"已修复：添加了空密码检查，2个测试通过。close #42"}]

压缩后——变成2条消息:

  消息1: User(role=user):
           content=[{type:text, text:"auth.py的login有bug，空密码崩溃"}]

  消息2: Assistant(role=assistant, stop_reason=end_turn):
           content=[{type:text, text:"已修复：添加了空密码检查，2个测试通过。close #42"}]
```

### 分轮

假设 messages 有 5 个用户文字输入：

```
turns = [
    [0, 8],    # 第 1 轮：messages[0:9]
    [9, 15],   # 第 2 轮：messages[9:16]
    [16, 22],  # 第 3 轮：messages[16:23]
    [23, 30],  # 第 4 轮：messages[23:31]
    [31, 45],  # 第 5 轮（当前轮）：messages[31:46]
]
```

### 只处理已完成的轮次

```python
completed_turns = turns[:-1] # ← 关键：只取前 4 个 turns，第 5 轮（当前轮）不处理
```

### 边界情况处理

**情况A：当前轮不压缩**

如果最后一轮还没有完成（最新的 assistant 消息的 stop_reason == "tool_use"），这一轮完全不碰。因为 LLM 正在调工具，下一轮需要这些 tool_use 信息来继续。

```
消息N-1: User: "改一下a.py的报错信息"
消息N:   Assistant: tool_use(Read a.py)       ← stop_reason=tool_use，当前轮未完成
→ L2 不碰这一轮
```

**情况B：第二轮的 user 消息是 tool_result**

对话中的第二轮通常不是用户发的，而是工具结果：

```
轮1结束: Assistant: "好的，我来处理" stop_reason=end_turn

轮2开始:
  消息: User: [tool_result: "Read的结果..."]      ← 这不是"用户说话"，是工具结果
  消息: Assistant: tool_use(Edit ...)
  ...

这种情况: 轮2的第一条user消息里没有text块（只有tool_result），无法提取"用户说了什么"。
→ 跳过这一轮，不压缩。等到L3再做处理——因为L3会给LLM完整的上下文让它判断。
```

**情况C：assistant 没发文本回复**

有时候一轮结束时 assistant 没发最终文本，而是直接 stop_reason=end_turn 但只有 tool_use 没有 text：

```
→ 取该轮 assistant 的最后一条消息的内容作为"最终回复"（即使是空的）
  如果完全没有 assistant 消息 → 跳过不压缩
```

### 关键参数

| 参数 | 默认值 | 说明 |
|---|---|---|
| 触发阈值 | 20条 tool_result | 全历史中 tool_result 总数超过此值才触发 L2 |
| 当前轮保护 | 是 | 最后一轮（未完成的轮）绝对不压缩 |

### 和之前 L3 micro_compact 的对比

```
之前的 L3 micro_compact:
  策略: 遍历所有 tool_result，只保留最近3条的完整内容，其余替换为占位符
  效果: 老工具输出变成 "[Earlier tool result compacted. Re-run if needed.]"
  缺点: 消息结构不变，user 原话和 assistant 最终结论混在大量占位符中间

新的 L2 compress_turn_to_text_only:
  策略: 整轮压缩，剥离全部工具链，只留 user 原话 + assistant 结论
  效果: 一轮从8条消息变成2条纯文本
  优点: 信息密度高，LLM 读完就知道"发生了什么"而不需要翻阅占位符
```

---

## L3: trim_summarize_inject —— 裁剪旧轮次 + LLM摘要 + 注入

### 解决的问题

这是整个压缩系统的核心。当对话进行到一定程度（轮数过多、token 接近窗口限制），必须做一次有信息损失的压缩。旧 L4 的做法是把全部历史压成 1 条摘要——这样做完 LLM 只剩下摘要，丢失了当前正在做的工作的精确上下文。

**关键洞察（来自 CowAgent）**：不要丢掉当前工作窗口。旧轮次的细节可以压成摘要，但最近几轮的完整上下文（工具链、文件内容、报错）必须保留——因为这些是 LLM 正在依赖的"工作记忆"。

### 详细算法

```
输入: messages 列表, model_context_window (模型上下文窗口大小)
输出: messages 列表（旧轮次被摘要替换，新轮次完整保留）

步骤1——计算保留边界:
  a. 获取模型窗口大小 model_context_window（例如 128K tokens）
  b. 定义保留上限 retention_limit = model_context_window × 30%
  c. 从最后一条消息往回遍历:
     - 逐条累计 token 数（使用 estimate_size 或更精确的 tokenizer）
     - 当累计 token 数 > retention_limit 时停下
     - 此时的位置就是"分界线"——分界线之后的消息保留，之前的裁剪
  d. 如果分界线之前的消息总数 < 5 轮 → 不裁剪（对话还太短，不值得压）
  e. 如果分界线正好落在某一轮的中间:
     - 如果切在 assistant(tool_use) 和 user(tool_result) 之间 → 分界线前移到该轮开始
     - 确保不会把 tool_use 和它的 tool_result 拆开

步骤2——提取被裁剪的消息:
  a. 分界线之前的所有消息 = trimmed_messages
  b. 分界线之后的所有消息 = kept_messages
  c. 记录 kept_messages 的第一条消息的原始文本（后面注入时用）

步骤3——生成摘要:
  a. 将 trimmed_messages 格式化为 JSON 字符串
  b. 如果字符串 > 80KB → 从最早的开始截断（保护 summarizer 自身不过载）
  c. 构建压缩请求:
     instruction = summarizer.build_compact_instruction()  # 9节模板 + 三处硬约束
     prompt = instruction + "\n\n--- Conversation History ---\n" + json_text
  d. 调用 LLM:
     response = client.messages.create(
         model=MODEL,
         messages=[{"role": "user", "content": prompt}],
         max_tokens=4000,
         # 注意: 不传 tools 参数，LLM 无法调用工具
     )
  e. 解析响应:
     - 提取 <summary> 标签内容
     - 如果无标签 → 取 </analysis> 之后的内容
     - 如果都没有 → 使用整个响应文本

步骤4——构建前缀消息:
  a. 构造前缀文本:
     prefix = (
       f"[系统：先前 {trimmed_turns} 轮对话摘要]\n\n"
       f"{summary}\n\n"
       f"最近的对话在下方继续。\n"
       f"---\n"
       f"{kept_messages[0]的原始user文本}"
     )
  b. 将 kept_messages[0] 的 user text 替换为 prefix
  c. 如果 kept_messages[0] 没有 user text（它是 tool_result）→ 新建一条 user 消息插入

步骤5——组装返回:
  return [prefix_message] + kept_messages[1:]
```

### 完整例子

假设有 40 轮对话，模型窗口 128K tokens，已用 110K tokens（> 80%，触发 L3）：

```
压缩前（40轮）:

  轮1:  User: "给我的项目加一个登录功能"
        Assistant: tool_use(Glob "**/*.py") → tool_result("auth.py, main.py...")
        Assistant: tool_use(Read auth.py) → tool_result("def login(): pass")
        Assistant: "你的项目已经有一个空的login函数，我来实现具体逻辑"

  轮2:  User: "用argon2，不要用bcrypt"
        Assistant: tool_use(Edit auth.py, old="bcrypt", new="argon2")
        Assistant: "已将哈希算法改为argon2"

  ...（大量类似轮次）...

  轮25: User: "session过期时间改成24小时"
        Assistant: tool_use(Edit config.py, old="3600", new="86400")
        Assistant: "已修改"

  轮26: User: "admin页面要加权限校验，只有admin角色能访问"
        Assistant: tool_use(Read admin.py)
        → ...
        → 大量工具调用，包括读取、编辑、测试

  ...（最近15轮是持续在做的admin权限功能）...

  轮40: User: "校验失败的时候报错信息太模糊了，换成'您没有权限访问此页面'"
        Assistant: tool_use(Edit admin.py) → ...  ← 当前正在进行的工作


步骤1——计算保留边界:
  model_context_window = 128K
  retention_limit = 128K × 30% = 38.4K
  从轮40往回走:
    轮40: ~3K → 累计3K
    轮39: ~4K → 累计7K
    ...
    轮26: ~2K → 累计35K  ← 到这里，还没超过38.4K
    轮25: ~3K → 累计38K → 超过38.4K → 分界线在轮26前
  → 保留: 轮26-40（15轮），裁剪: 轮1-25（25轮）


步骤2——提取被裁剪的消息:
  trimmed_messages = 轮1到轮25的所有消息
  kept_messages = 轮26到轮40的所有消息
  kept_messages[0] 的原始文本 = "admin页面要加权限校验，只有admin角色能访问"


步骤3——生成摘要:
  把轮1-25发给LLM → 返回:

  <analysis>...</analysis>
  <summary>
  ## 1. 请求意图
  用户要求为项目添加登录功能，指定使用argon2哈希算法...

  ## 2. 技术架构
  - 认证模块: auth.py，使用argon2-cffi库
  - 会话管理: config.py中SESSION_TIMEOUT改为86400秒
  ...

  ## 3. 文件与代码
  - auth.py: login()函数使用argon2.hash()和argon2.verify()
  - auth.py: reset_password()生成长度为32的随机令牌
  - config.py: SESSION_TIMEOUT = 86400
  ...

  ## 6. 全部用户消息
  - 给我的项目加一个登录功能
  - 用argon2，不要用bcrypt
  - 密码重置也加上，发送邮件的那种
  - session过期时间改成24小时
  ...

  ## 9. 下一步
  用户最后说："session过期时间改成24小时"
  </summary>


步骤4——构建前缀消息:
  前缀文本 = """[系统：先前25轮对话摘要]

  ## 1. 请求意图
  用户要求为项目添加登录功能，指定使用argon2哈希算法...
  ...

  最近的对话在下方继续。
  ---
  admin页面要加权限校验，只有admin角色能访问"""


步骤5——组装:
  最终 messages = [
    {role:user, content: [前缀文本]},     ← 轮26的user消息，文本前加了摘要
    轮26的剩余消息（tool_use, tool_result...）,
    轮27全部,
    ...
    轮40全部                                 ← 完整保留
  ]


最终结果:
  之前: 40轮，110K tokens
  之后: 16"轮"（1条前缀 + 15条完整轮次），约35K tokens
  剩余: 128K - 35K ≈ 93K token 可用于继续对话
```

### 边界情况

**情况A：分界线切在 tool_use 和 tool_result 之间**

```
轮25:
  User: "改一下session过期时间"
  Assistant: tool_use(Edit config.py)     ← stop_reason=tool_use

--- 分界线切在这里 ---

轮26:
  User: [tool_result: "Edited config.py"]  ← 这是轮25的工具结果！
  Assistant: "已修改"

→ 分界线前移到轮25开始处，保证轮25的 tool_use/tool_result 不分离
→ 裁剪: 轮1-24，保留: 轮25-40
```

**情况B：保留的消息太少**

```
如果保留的轮次 < 2 轮 → 说明对话非常集中在一个巨大轮次上
→ 不裁剪，改用L2 compress_turn_to_text_only 做轮内压缩
→ 如果还是超限 → 走应急路径
```

**情况C：被裁剪的消息太少**

```
如果被裁剪的轮次 < 3 轮 → 做摘要没意义，信息量太小
→ 跳过L3，不执行压缩
```

**情况D：摘要生成失败**

```
如果 LLM 调用失败（网络超时、模型过载等）:
→ 降级为纯文本拼接:
  从被裁剪的消息中提取每个 user 文本 → 拼接成 "用户问了: ...; ...; ..."
  不做摘要，直接作为前缀注入
→ 至少保留了用户说了什么
```

### 和旧 L4 compact_history 的本质区别

```
旧L4:

  压缩前: [轮1] [轮2] ... [轮39] [轮40]
  压缩后: [一条摘要消息，包含了40轮的浓缩内容]

  问题: LLM 下一步要说"admin权限校验的报错信息改成'您没有权限访问此页面'"
        但轮40的完整上下文没了——LLM 不记得 admin.py 当前的代码长什么样，
        不记得之前试过哪几种报错措辞，不记得校验逻辑改了几个版本。
        → 只能重新读文件，浪费一轮

新L3:

  压缩前: [轮1] [轮2] ... [轮25] | [轮26] ...[轮40]
                        ↑ 裁剪点
  压缩后: [轮1-25摘要 + 轮26原话] [轮27] ...[轮40]

  优势: 轮26-40的完整工具链全部保留——admin.py的每一次编辑、每一次测试、
        每一份报错都还在上下文中。LLM 读完摘要知道"之前做了什么"，
        然后基于最近15轮的完整信息继续工作。不需要重新读文件。
```

### 关键参数

| 参数 | 默认值 | 说明 |
|---|---|---|
| `TOKEN_RATIO` | 0.8 | 总 token 超过模型窗口的 80% 触发 L3 |
| `MAX_TURNS` | 30 | 轮数超过 30 轮触发 L3 |
| `RETENTION_RATIO` | 0.3 | 保留消息的 token 预算（模型窗口的 30%） |
| `MIN_TRIM_TURNS` | 3 | 至少裁剪 3 轮才值得调 LLM 做摘要 |
| `MIN_KEEP_TURNS` | 2 | 至少保留 2 轮完整消息，否则走 L2 |
| `TRIM_TEXT_LIMIT` | 80KB | 发给 summarizer 的消息文本上限 |

---

## 摘要生成

### 提示词结构

由 `memory/summarizer.py` 的 `build_compact_instruction()` 生成，沿用在 `prompt/compact_prompt.py` 中已经经过讨论的 9 节模板（英文）：

```
CRITICAL: Text-only response. You MUST NOT call any tools.
...（4条禁止工具调用的声明）

Your task is to create a detailed summary...

<analysis> / <summary> 两段式结构

<summary> 内9节:

## 1. Request Intent       — 用户初始想完成什么
## 2. Technical Architecture — 技术栈、架构决策、设计模式
## 3. Files and Code        — 所有创建/修改/读取的文件，关键代码
## 4. Errors and Fixes      — 每个错误的时间线：错误→原因→修复
## 5. Resolved Issues       — 一句话：什么问题→如何解决
## 6. All User Messages (VERBATIM) — 逐条原样，不得改写
## 7. Pending TODOs         — 未完成的任务
## 8. Current Work          — 当前正在做的具体任务
## 9. Next Steps            — 带 DIRECT QUOTE: "用户最后说：'...'"
```

### 三处硬约束

| 位置 | 约束 | 防止的失败模式 |
|---|---|---|
| 开头 | `CRITICAL: Text-only response. You MUST NOT call any tools.` + 4 条否定句 | LLM 在压缩任务中调用 read/bash 工具，浪费一轮 |
| 第6节 | `VERBATIM — Do NOT paraphrase, omit, or translate` | LLM 压缩后丢失用户原始措辞（如"用argon2不要用bcrypt"这种精确指令） |
| 第9节 | `MUST include DIRECT QUOTE: "The user last said: '...'"` | 下一轮 LLM 不知道"当前正在做什么"，需要靠原文重新定位 |

### 摘要解析

LLM 返回后：
1. 提取 `<summary>` 标签之间的内容 → 这就是最终的摘要文本
2. `<analysis>` 丢弃——只是提示词中让 LLM 组织思路的中间产物
3. 如果没有标签 → 回退取 `</analysis>` 之后的内容
4. 如果都没有 → 使用整个响应文本

---

## 触发系统

### 四条触发路径

所有触发统一通过 `memory/compressor.py` 中的 `ContextCompressor.compress()` 入口：

```python
class ContextCompressor:
    def __init__(self, model, max_turns=30, token_ratio=0.8):
        self.model = model
        self.max_turns = max_turns
        self.token_ratio = token_ratio

    def compress(self, messages, force_level=None) -> list:
        """统一入口。
        force_level="light" → L2 only
        force_level="deep"  → L3 only（compact 工具手动触发）
        force_level=None    → 自动判断
        """

    def _should_light_compress(self, messages) -> bool:
        """L2触发: 全历史 tool_result > 20"""

    def _should_deep_compress(self, messages) -> bool:
        """L3触发: 轮数 > max_turns 或 token > token_ratio × 窗口"""

    def _count_turns(self, messages) -> int: ...
    def _estimate_tokens(self, messages) -> int: ...
```

### 各触发路径详情

| 触发路径 | 条件 | 动作 | 优先级 |
|---|---|---|---|
| **自动—轮数** | 对话轮次 > 30 | L3 裁剪+摘要+注入 | 常规 |
| **自动—Token** | token > 模型窗口80% | L3 裁剪+摘要+注入 | 常规 |
| **手动** | LLM 调用 `compact` 工具，返回 `[COMPACT_TRIGGER]` | L3 force_level="deep" | LLM 自主 |
| **应急** | API 返回 `prompt_too_long` / 413 | 激进裁剪（保留5轮+摘要），重试 | 紧急 |

### agent_loop 集成

```python
# 之前的调用方式（4个独立函数调用）:
messages[:] = tool_result_budget(messages)
messages[:] = snip_compact(messages)        # 删除
messages[:] = micro_compact(messages)       # 替换
if estimate_size(messages) > CONTEXT_LIMIT:
    messages[:] = compact_history(messages)  # 替换

# 之后的调用方式（1个统一入口）:
from memory import ContextCompressor

compressor = ContextCompressor(client, MODEL)
messages[:] = compressor.compress(messages)
```

agent_loop 中 compact 工具的处理：

```python
result = execute_tool(block, mgr)

if block.name == "compact":
    if result.status == "success" and result.result == "[COMPACT_TRIGGER]":
        messages[:] = compressor.compress(messages, force_level="deep")
        compact_happened = True
        break
```

---

## 应急路径: reactive_compact

> 当 Anthropic API 报 `prompt_too_long` / `too many tokens` 错误时，在抛出异常前拦截，执行应急压缩后重试。

- 普通 compress（L2/L3）是**主动预防型**——token数接近阈值时提前压缩
- reactive_compact 是**被动救火型**——API已经拒绝了请求，必须立刻砍掉大部分历史才能继续

```
1. 把全部消息发给 LLM → 生成摘要（和 L3 同样的 9 节模板）
2. 只保留最近 5 轮的完整消息
3. 摘要 + 5轮 = 最终消息列表
4. 重试 API 调用
5. 如果仍然溢出（极端情况）→ 清空全部消息，重新开始
6. 最多重试 MAX_REACTIVE_RETRIES = 3 次
```

和 L3 的区别：

| | L3 常规压缩 | 应急压缩 |
|---|---|---|
| **触发** | 预防性（超阈值前） | 响应性（API报错后） |
| **保留轮数** | ~30% 窗口 | 固定 5 轮 |
| **裁剪量** | 最早 N 轮 | 除最近 5 轮外全部 |
| **重试** | 不需要 | 最多 3 次 |
| **摘要范围** | 只摘要被裁剪的部分 | 摘要整个历史（因为紧急） |

---

## 不改动

以下内容从现有 `compact.py` 中原封不动搬移到对应模块：

- `TOOL_RESULTS_DIR`、`TRANSCRIPT_DIR` 配置路径
- `write_transcript()` —— 压缩前把完整对话存档为 JSONL
- `persist_large_output()` —— 大文件落盘到 `.task_outputs/tool-results/`
- `_block_type()` —— 兼容 dict 和 SDK 对象的 type 读取
- `_message_has_tool_use()` —— 判断一条 assistant 消息是否发起工具调用
- `_is_tool_result_message()` —— 判断一条 user 消息是否携带工具执行结果
- `collect_tool_results()` —— 收集所有 tool_result 块的索引
- `estimate_size()` —— 粗粒度消息体积估算

所有辅助函数的内部逻辑不重写，只改归属文件。

---

## 扩展性设计

`memory/` 的结构使得未来可以加入长期记忆模块而不需要修改现有压缩逻辑：

```
memory/
    compressor.py       ← 上下文压缩（本次设计）
    summarizer.py       ← LLM 摘要生成
    trimmer.py          ← 消息裁剪工具
    config.py           ← 阈值常量
    [未来] archiver.py          ← 日级文件归档（CowAgent 第二层）
    [未来] distiller.py         ← Deep Dream 蒸馏到 MEMORY.md（CowAgent 第三层）
    [未来] retriever.py         ← 跨归档记忆的向量检索
    [未来] episode_detector.py  ← 基于 todo_write 的子任务边界检测
```

### 回调机制

`compressor.py` 的 `ContextCompressor` 暴露一个回调槽位：

```python
class ContextCompressor:
    def __init__(self, ...):
        self.on_trim_callbacks: list[Callable] = []

    def on_trim(self, callback: Callable):
        """注册回调: callback(trimmed_messages, summary)。
        每次 L3 裁剪摘要后调用。"""
        self.on_trim_callbacks.append(callback)
```

未来 `archiver.py` 可以挂载到此回调：

```python
# 未来 usage:
compressor = ContextCompressor(client, MODEL)
compressor.on_trim(lambda msgs, summary: archiver.archive(msgs, summary))
```

这样每次 L3 裁剪时，被裁剪的消息自动归档到日级文件。归档模块和压缩模块完全解耦。

### Episode 分段扩展点

未来如果需要在 L3 之前按子任务边界切分（而不是一刀切），只需：

1. 新增 `memory/episode_detector.py`：监听 `todo_write` 的 completed 信号，标记子任务边界
2. 修改 `compressor.py` 的 `_should_deep_compress()`：当检测到子任务完成时，只压缩该子任务覆盖的轮次，而不是一刀切最早 N 轮
3. L3 的 trim/extract/summarize/inject 流程完全不变——只是输入的消息范围变了
