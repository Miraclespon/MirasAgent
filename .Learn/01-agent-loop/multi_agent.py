# -*- coding: utf-8 -*-
import json  # JSON 序列化/反序列化
import random  # 生成随机 request_id
import threading  # 多线程支持（队友跑在独立线程）
import time  # 时间戳

from protocol import InboxMessage, InboxMetadata, PendingRequest  # 数据结构
from protocol_types import InboxMsgType, InboxMsgStatus, response_type_of  # Enum 类型

from config import MAILBOX_DIR, active_teammates, client, MODEL  # 全局配置


class MessageBus:
    """基于文件的消息总线。每个 Agent 有一个 .jsonl 收件箱。
    读取是消费式的：read_text + unlink（读完即删）。
    教学版没有文件锁；真实 CC 使用 proper-lockfile。"""

    def __init__(self) -> None:
        self.pending_requests: dict[str, PendingRequest] = {}

    def send_with_msg(self, msg: InboxMessage):
        inbox_file = MAILBOX_DIR / f"{msg.target}.jsonl"
        with open(inbox_file, "a") as f:
            f.write(json.dumps(msg.to_dict()) + "\n")
        print(f"  \033[33m[bus] {msg.sender} → {msg.target}: "
              f"{msg.content[:50]}\033[0m")

    def send(self, from_agent: str, to_agent: str, content: str,
             msg_type: InboxMsgType = InboxMsgType.MESSAGE,
             metadata: dict | None = None) -> None:
        """发送消息：构造 InboxMessage → 写入目标收件箱 JSONL。"""
        msg = InboxMessage(
            sender=from_agent,
            target=to_agent,
            content=content,
            msg_type=InboxMsgType(msg_type),
            metadata=InboxMetadata.from_dict(metadata),
            ts=time.time(),
        )
        inbox_file = MAILBOX_DIR / f"{to_agent}.jsonl"
        with open(inbox_file, "a") as f:
            f.write(json.dumps(msg.to_dict()) + "\n")
        print(f"  \033[33m[bus] {from_agent} → {to_agent}: "
              f"{content[:50]}\033[0m")

    def read_inbox(self, agent: str) -> list[InboxMessage]:
        """读取收件箱：解析 JSONL → list[InboxMessage]，读完即删。"""
        inbox_file = MAILBOX_DIR / f"{agent}.jsonl"
        if not inbox_file.exists():
            return []
        msgs = [InboxMessage.from_dict(json.loads(line))
                for line in inbox_file.read_text().splitlines()
                if line.strip()]
        inbox_file.unlink()
        return msgs


# 全局消息总线实例
BUS = MessageBus()


def new_request_id() -> str:
    """生成一个新的请求 ID，格式：req_ 后跟 6 位随机数字。"""
    return f"req_{random.randint(0, 999999):06d}"


def resolve_request(bus: MessageBus, response_type: InboxMsgType, request_id: str, approve: bool) -> None:
    """通过 request_id 将响应关联到原始请求。
    由请求类型自动推导期望的响应类型。"""
    request = bus.pending_requests.get(request_id)
    if not request:
        print(f"  \033[31m[protocol] unknown request_id: {request_id}\033[0m")
        return
    # 由请求消息类型推导期望的响应类型
    expected = response_type_of(request.msg.msg_type)
    if expected and response_type != expected:
        print(f"  \033[31m[protocol] type mismatch: expected {expected}, "
              f"got {response_type}\033[0m")
        return
    # 忽略重复响应
    if request.status != InboxMsgStatus.PENDING:
        print(f"  \033[33m[protocol] {request_id} already {request.status}, "
              f"ignoring duplicate\033[0m")
        return
    del bus.pending_requests[request_id]
    result = "APPROVED" if approve else "REJECTED"
    icon = "OK" if approve else "NO"
    color = "32" if approve else "31"
    print(f"  \033[{color}m[protocol] {request.msg.msg_type} {icon} "
          f"({request_id}: {result})\033[0m")


def lead_handle_messages() -> list[str]:
    """Lead统一消费收件箱，路由协议消息，返回可注入上下文的摘要行列表。"""
    msgs = BUS.read_inbox("lead")
    lines: list[str] = []
    for msg in msgs:
        req_id = msg.metadata.request_id
        sender = msg.sender

        if msg.msg_type == InboxMsgType.RESULT:
            lines.append(f"[teammate {sender}] {msg.content}")

        elif msg.msg_type == InboxMsgType.MESSAGE:
            lines.append(f"[teammate {sender}] {msg.content}")

        elif not req_id:
            continue

        elif msg.msg_type == InboxMsgType.SHUTDOWN_RESPONSE:
            resolve_request(BUS, msg.msg_type, req_id, msg.metadata.approve)
            lines.append(f"[system] {sender} has shut down")

        elif msg.msg_type == InboxMsgType.PLAN_APPROVAL_REQUEST:
            BUS.pending_requests[req_id] = PendingRequest(msg=msg)
            lines.append(f"Plan from {sender} (req: {req_id}) needs review.\n"
                         f"Use review_plan(\"{req_id}\", approve=True/False) to respond.\n"
                         f"Plan: {msg.content[:200]}")

        elif msg.msg_type == InboxMsgType.PERMISSION_REQUEST:
            BUS.pending_requests[req_id] = PendingRequest(msg=msg)
            lines.append(f"[{sender} requested permission] {msg.content[:200]}")

        elif msg.msg_type == InboxMsgType.IDLE_NOTIFICATION:
            lines.append(f"[system] {sender} is idle")

    return lines


def teammate_handle_message(name: str, msg: InboxMessage, messages: list) -> bool:
    """处理收件箱中的一条消息，返回 True 表示队友应当停止循环。"""
    msg_type = msg.msg_type
    metadata = msg.metadata
    req_id = metadata.request_id

    if msg_type == InboxMsgType.SHUTDOWN_REQUEST:
        BUS.send(name, "lead", "Shutting down.", InboxMsgType.SHUTDOWN_RESPONSE,
                 metadata={"request_id": req_id})
        return True

    if msg_type == InboxMsgType.PLAN_APPROVAL_RESPONSE:
        text = "[Plan approved]" if metadata.approve else f"[Plan rejected] {msg.content}"
        messages.append({"role": "user", "content": text})

    if msg_type in (InboxMsgType.MESSAGE, InboxMsgType.RESULT):
        messages.append({"role": "user",
                         "content": f"<inbox>{json.dumps(msg.to_dict())}</inbox>"})

    return False


def spawn_teammate_thread(teammate: str, role: str, prompt: str, tools: list, handlers: dict) -> str:
    """
    每轮 LLM 调用后进入 idle 轮询，等待 inbox 消息。
    收到 shutdown_request 后回复 shutdown_response 并退出。"""
    if teammate in active_teammates:
        return f"Teammate '{teammate}' already exists"

    system = (f"You are '{teammate}', a {role}. "
              f"Use tools to complete tasks. "
              f"Check inbox for protocol messages from Lead.")

    def run() -> None:
        messages = [{"role": "user", "content": prompt}]

        alive = True
        while alive:
            inbox_msgs = BUS.read_inbox(teammate)
            for msg in inbox_msgs:
                alive = alive and not teammate_handle_message(teammate, msg, messages)
            if not alive: break
            # 收件箱空且不是第一轮 → idle，不调 LLM
            if not inbox_msgs and len(messages) > 1:
                time.sleep(1)
                continue
            # LLM turn
            try:
                response = client.messages.create(
                    model=MODEL, system=system, messages=messages[-20:],
                    tools=tools, max_tokens=8000)
            except Exception:
                break
            messages.append({"role": "assistant", "content": response.content})

            if response.stop_reason == "tool_use":
                # 执行工具调用
                results = []
                for block in response.content:
                    if block.type == "tool_use":
                        handler = handlers.get(block.name)
                        output = handler.invoke(block.input) if handler else "Unknown"
                        results.append({"type": "tool_result",
                                        "tool_use_id": block.id,
                                        "content": str(output)})
                messages.append({"role": "user", "content": results})
            else:
                # Idle：等待 inbox 消息
                time.sleep(1)

        # 发送最终摘要给 Lead
        summary = "Done."
        for msg in reversed(messages):
            if msg["role"] == "assistant" and isinstance(msg["content"], list):
                for b in msg["content"]:
                    if getattr(b, "type", None) == "text":
                        summary = b.text
                        break
                else:
                    continue
                break
        BUS.send(teammate, "lead", summary, InboxMsgType.RESULT)
        active_teammates.pop(teammate, None)
        # 清理队友的 mailbox
        (MAILBOX_DIR / f"{teammate}.jsonl").unlink(missing_ok=True)
        print(f"  \033[32m[teammate] {teammate} finished\033[0m")

    active_teammates[teammate] = True
    threading.Thread(target=run, daemon=True).start()
    print(f"  \033[36m[teammate] {teammate} spawned as {role}\033[0m")
    return f"Teammate '{teammate}' spawned as {role}"
