# Compact 孤儿 tool_use 问题与解决方案

## 1. 问题现象

Agent 在运行过程中调用 `compact` 工具后，下一轮 API 调用立即报 400 错误：

```
anthropic.BadRequestError: Error code: 400 - {
  'error': {
    'message': 'messages.17: `tool_use` ids were found without `tool_result` blocks 
                immediately after: call_00_DZaxV0w2CdPGGaVY03gO0024. 
                Each `tool_use` block must have a corresponding `tool_result` block 
                in the next message.',
    'type': 'invalid_request_error'
  }
}
```

**触发场景**：主 Agent 在一个 turn 中同时调用了 `compact` 和其他工具（如 `bash`、`write_file`），或者单独调用 `compact`。

---

## 2. Anthropic API 的配对约束

Anthropic Messages API 有一条硬性约束：

> **每个 `tool_use` block 必须在紧随其后的 `user` 消息中有对应的 `tool_result` block，且 `tool_use_id` 必须匹配。**

消息结构示例（正确）：

```json
[
  {"role": "assistant", "content": [
    {"type": "tool_use", "id": "call_001", "name": "compact", "input": {...}},
    {"type": "tool_use", "id": "call_002", "name": "bash", "input": {...}}
  ]},
  {"role": "user", "content": [
    {"type": "tool_result", "tool_use_id": "call_001", "content": "[Content compacted]"},
    {"type": "tool_result", "tool_use_id": "call_002", "content": "output..."}
  ]}
]
```

如果 `call_001` 的 `tool_result` 缺失，API 直接拒绝，返回 400。

---

## 3. 问题根因

### 原始代码逻辑（有 bug）

```python
# main.py — 工具调用循环
for block in response.content:
    if block.type != "tool_use":
        continue

    result = execute_tool(block, tool_manager)

    # compact 特殊处理
    if block.name == "compact":
        if result.status == "success" and result.result == "[COMPACT_TRIGGER]":
            messages[:] = compressor.compress(messages, force_level="deep")
            compact_happened = True
            break  # ← 问题 1：break 跳出，后续工具的 tool_result 没追加

# 循环结束后
if compact_happened:
    continue  # ← 问题 2：continue 跳过 tool_result 追加，直接进下一轮

user_content = list(results)
messages.append({"role": "user", "content": user_content})  # tool_result 在这里追加
```

### 两个致命问题

| 问题 | 表现 | 后果 |
|------|------|------|
| **`break` 跳出循环** | compact 后面的工具没处理 | 后续工具的 tool_use 没有 tool_result |
| **`continue` 跳过追加** | compact 自身的 tool_result 没追加到 messages | compact 的 tool_use 没有 tool_result |

### 时序图

```
Turn N:
  LLM 返回: [tool_use(compact, id=call_001), tool_use(bash, id=call_002)]
  
  循环处理:
    block 1 (compact):
      → execute → [COMPACT_TRIGGER]
      → compress(messages)  ← 立即压缩
      → break               ← 跳出循环，bash 没处理
  
  compact_happened = True → continue  ← 跳过 tool_result 追加
  
  messages 现在的状态:
    ...
    {"role": "assistant", "content": [tool_use(compact), tool_use(bash)]}
    ← 没有 user 消息！call_001 和 call_002 都没有 tool_result

Turn N+1:
  API 调用 → 400 错误：call_001 和 call_002 缺少 tool_result
```

---

## 4. 额外复杂度：背景任务

主 Agent 的工具循环还处理背景任务（`should_run_background`），这类工具的 tool_result 也要追加：

```python
if should_run_background(block.name, block.input):
    bg_id = start_background_task(block)
    results.append({"type": "tool_result", "tool_use_id": block.id,
                    "content": f"[Background task {bg_id} started]..."})
```

如果 compact 在背景任务之前被调用并 `break`，背景任务的 tool_result 也会被跳过。

---

## 5. 解决方案

### 核心思路：**延迟压缩 + 占位 tool_result**

不在工具循环内立即压缩，而是：
1. compact 触发时，补一个**占位 tool_result**（`[Content compacted]`）
2. 用 `continue` 继续处理剩余工具（不用 `break`）
3. 所有工具处理完、tool_result 全部追加到 messages 后，**再执行压缩**

### 修复后的代码

```python
# main.py — 工具调用循环（修复后）
for block in response.content:
    if block.type != "tool_use":
        continue

    # 背景任务
    if should_run_background(block.name, block.input):
        bg_id = start_background_task(block)
        results.append({"type": "tool_result", "tool_use_id": block.id,
                        "content": f"[Background task {bg_id} started]..."})
        continue

    # 同步工具调用
    result = execute_tool(block, tool_manager)

    # compact 特殊处理：补占位 tool_result，标记后继续处理剩余工具
    if block.name == "compact":
        if result.status == "success" and result.result == "[COMPACT_TRIGGER]":
            results.append({"type": "tool_result", "tool_use_id": block.id,
                            "content": "[Content compacted]"})
            compact_happened = True
            continue  # ← 继续处理下一个工具，不 break

    # 普通工具
    results.append({"type": "tool_result", "tool_use_id": block.id,
                    "content": str(result.result)})

# 循环结束后
user_content = list(results)
messages.append({"role": "user", "content": user_content})

# compact 延迟压缩：此时 messages 配对完整，压缩安全
if compact_happened:
    messages[:] = compressor.compress(messages, force_level="deep")
```

### 修复后时序图

```
Turn N:
  LLM 返回: [tool_use(compact, id=call_001), tool_use(bash, id=call_002)]
  
  循环处理:
    block 1 (compact):
      → execute → [COMPACT_TRIGGER]
      → results.append(tool_result(call_001, "[Content compacted]"))  ← 占位
      → compact_happened = True
      → continue  ← 继续处理下一个

    block 2 (bash):
      → execute → "output..."
      → results.append(tool_result(call_002, "output..."))

  循环结束:
    messages.append(user_content)  ← 两个 tool_result 都追加了

  compact_happened = True:
    messages[:] = compressor.compress(messages, force_level="deep")  ← 延迟压缩

  messages 现在的状态:
    ...
    {"role": "assistant", "content": [tool_use(compact), tool_use(bash)]}
    {"role": "user", "content": [
      tool_result(call_001, "[Content compacted]"),
      tool_result(call_002, "output...")
    ]}
    ← 配对完整！

  → 压缩执行（可能裁剪旧消息，但保留最新的配对）

Turn N+1:
  API 调用 → 成功
```

---

## 6. 关键设计决策

### 为什么用占位 tool_result 而不是跳过 compact 的 tool_use？

跳过 tool_use 需要修改 `assistant` 消息的 content 列表，删除 compact 的 tool_use block。这会破坏消息的完整性，且如果 LLM 在同一 turn 调用了多个工具，删除其中一个 block 的逻辑很复杂。

占位 tool_result 更简单：保持 assistant 消息不变，只在 user 消息里补一个占位内容。

### 为什么延迟压缩而不是立即压缩？

立即压缩会裁剪 messages，但此时 compact 后面可能还有其他工具的 tool_use 没处理。如果压缩把 assistant 消息裁掉了，那些 tool_use 就永远没有 tool_result 了。

延迟压缩保证：所有 tool_use 都有 tool_result 后，再执行压缩。压缩器会保留最近的几轮消息（`MIN_KEEP_TURNS = 2`），所以最新的 tool_use/tool_result 配对不会被裁掉。

### 为什么用 `continue` 而不是 `break`？

`break` 会跳出整个工具循环，导致 compact 后面的工具不执行。如果 LLM 在同一 turn 调用了 `[compact, bash, write_file]`，`break` 会让 `bash` 和 `write_file` 的 tool_use 没有 tool_result。

`continue` 只跳过当前 compact 的后续逻辑（普通 tool_result 追加），继续处理下一个工具。

---

## 7. 测试验证

### 场景 1：单独调用 compact

```
LLM 返回: [tool_use(compact)]
→ 占位 tool_result 追加
→ 延迟压缩
→ 下一轮 API 成功
```

### 场景 2：compact + 其他工具

```
LLM 返回: [tool_use(compact), tool_use(bash), tool_use(write_file)]
→ compact 占位 tool_result
→ bash 正常 tool_result
→ write_file 正常 tool_result
→ 延迟压缩
→ 下一轮 API 成功
```

### 场景 3：背景任务 + compact

```
LLM 返回: [tool_use(bash, 长命令), tool_use(compact)]
→ bash 走背景任务路径，tool_result = "[Background task started]"
→ compact 占位 tool_result
→ 延迟压缩
→ 下一轮 API 成功
```

---

## 8. 总结

| 维度 | 修复前 | 修复后 |
|------|--------|--------|
| compact 的 tool_result | 缺失 | 占位 `[Content compacted]` |
| compact 后面的工具 | 不执行（`break`） | 正常执行（`continue`） |
| 压缩时机 | 循环内立即压缩 | 循环结束后延迟压缩 |
| 压缩时消息配对 | 不完整 | 完整 |
| API 调用结果 | 400 错误 | 成功 |

**核心教训**：Anthropic API 的 tool_use/tool_result 配对约束是刚性的，任何破坏配对的操作（裁剪、跳过、删除）都会导致 400 错误。处理特殊工具（如 compact）时，必须保证配对完整性优先于其他逻辑。
