import json
import random
import threading
import time
from pathlib import Path

from type.protocol_types import AgentStatus
from config import WORKDIR, MODEL, client
from protocol import InboxMessage, InboxMetadata, PendingRequest
from type.protocol_types import InboxMsgStatus, InboxMsgType, response_type_of
from task import scan_unclaimed_tasks, claim_task
from utils.utils import create_xml, execute_tool

# ═══ multi-agent 模块配置 ═══
MAILBOX_DIR = WORKDIR / ".mailbox"
MAILBOX_DIR.mkdir(exist_ok=True)
active_teammates: dict[str, bool] = {}   # Track spawned teammates
IDLE_POLL_INTERVAL = 5   # seconds
IDLE_TIMEOUT = 60         # seconds


class MessageBus:
    """基于文件的消息总线。每个 Agent 对应一个 .jsonl 收件箱。
    读取是消费式的：read_text + unlink（读完即删）。
    教学版没有文件锁；真实系统应使用文件锁。"""

    def __init__(self) -> None:
        self.pending_requests: dict[str, PendingRequest] = {}

    def send_with_msg(self, msg: InboxMessage):
        inbox_file = MAILBOX_DIR / f"{msg.target}.jsonl"
        with open(inbox_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(msg.to_dict(), ensure_ascii=False) + "\n")
        one_line = msg.content.split("\n")[0][:80]
        print(
            f"  \033[33m[bus] {msg.sender} -> {msg.target}: "
            f"{one_line}\033[0m"
        )

    def send(
            self,
            from_agent: str,
            to_agent: str,
            content: str,
            msg_type: InboxMsgType = InboxMsgType.MESSAGE,
            metadata: dict | None = None,
    ) -> None:
        """发送消息：构造 InboxMessage -> 写入目标收件箱 JSONL。"""
        msg = InboxMessage(
            sender=from_agent,
            target=to_agent,
            content=content,
            msg_type=InboxMsgType(msg_type),
            metadata=InboxMetadata.from_dict(metadata),
            ts=time.time(),
        )
        inbox_file = MAILBOX_DIR / f"{to_agent}.jsonl"
        with open(inbox_file, "a", encoding="utf-8") as f:
            f.write(json.dumps(msg.to_dict(), ensure_ascii=False) + "\n")
        one_line = content.split("\n")[0][:80]
        print(
            f"  \033[33m[bus] {from_agent} -> {to_agent}: "
            f"{one_line}\033[0m"
        )

    def read_inbox(self, agent: str) -> list[InboxMessage]:
        """读取收件箱：解析 JSONL -> list[InboxMessage]，读完即删。"""
        inbox_file = MAILBOX_DIR / f"{agent}.jsonl"
        if not inbox_file.exists():
            return []
        msgs = [
            InboxMessage.from_dict(json.loads(line))
            for line in inbox_file.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        inbox_file.unlink()
        return msgs


BUS = MessageBus()


def new_request_id() -> str:
    """生成一个新的请求 ID，格式：req_ 后跟 6 位随机数字。"""
    return f"req_{random.randint(0, 999999):06d}"


def resolve_request(
        bus: MessageBus,
        response_type: InboxMsgType,
        request_id: str,
        approve: bool,
) -> None:
    """通过 request_id 将响应关联到原始请求。
    由请求类型自动推导期望的响应类型。"""
    request = bus.pending_requests.get(request_id)
    if not request:
        print(f"  \033[31m[protocol] unknown request_id: {request_id}\033[0m")
        return
    expected = response_type_of(request.msg.msg_type)
    if expected and response_type != expected:
        print(
            f"  \033[31m[protocol] type mismatch: expected {expected}, "
            f"got {response_type}\033[0m"
        )
        return
    if request.status != InboxMsgStatus.PENDING:
        print(
            f"  \033[33m[protocol] {request_id} already {request.status}, "
            "ignoring duplicate\033[0m"
        )
        return
    # del bus.pending_requests[request_id]
    request.status = InboxMsgStatus.APPROVED if approve else InboxMsgStatus.REJECTED
    icon = "OK" if approve else "NO"
    color = "32" if approve else "31"
    print(
        f"  \033[{color}m[protocol] {request.msg.msg_type} {icon} "
        f"({request_id}: {request.status})\033[0m"
    )


def lead_handle_inbox(route_protocol: bool = True) -> list[str]:
    """Lead 统一消费收件箱，路由协议消息，返回可注入上下文的摘要行列表。"""

    msgs = BUS.read_inbox("lead")
    lines: list[str] = []
    if msgs:
        print(
            f"  \033[35m[lead_inbox] {len(msgs)} msgs: {[(m.msg_type.value, m.metadata.request_id) for m in msgs]}\033[0m")

    for msg in msgs:
        req_id = msg.metadata.request_id
        sender = msg.sender

        if msg.msg_type == InboxMsgType.RESULT:
            lines.append(f"[teammate {sender}] "
                         f"{create_xml(tag='Result',
                                       summary=msg.metadata.summary,
                                       content=msg.content)}")

        elif msg.msg_type == InboxMsgType.MESSAGE:
            lines.append(f"[teammate {sender}] "
                         f"{create_xml(tag='Message', content=msg.content)}")
        if req_id and not route_protocol:
            continue
        elif msg.msg_type == InboxMsgType.SHUTDOWN_RESPONSE:
            resolve_request(BUS, msg.msg_type, req_id, msg.metadata.approve)
            active_teammates[sender] = not msg.metadata.approve
            lines.append(f"[system] "
                         f"{create_xml(
                             tag=msg.msg_type, teammate=sender,
                             content=msg.content,
                             approved=msg.metadata.approve,
                         )}")
        # 计划通过请求
        elif msg.msg_type == InboxMsgType.PLAN_APPROVAL_REQUEST:
            BUS.pending_requests[req_id] = PendingRequest(msg=msg)
            description = "Plan needs review.Use tool review_plan(request_id,True/False) to respond."
            lines.append(
                f"[teammate {sender}]:"
                f"{create_xml(
                    tag='Plan',
                    description=description,
                    request_id=req_id,
                    content=msg.content
                )}"
            )

        elif msg.msg_type == InboxMsgType.PERMISSION_REQUEST:
            BUS.pending_requests[req_id] = PendingRequest(msg=msg)
            lines.append(
                f"[{sender} requested permission] "
                f"{create_xml(tag='Permission',
                              content=msg.content,
                              request_id=req_id)}")

        elif msg.msg_type == InboxMsgType.IDLE_NOTIFICATION:
            lines.append(f"[system] {sender} is idle")

    return lines


def teammate_handle_message(name: str, msg: InboxMessage, messages: list) -> bool:
    """处理收件箱中的一条消息，返回 True 表示队友应停止循环。"""
    from utils.utils import create_xml
    msg_type = msg.msg_type
    metadata = msg.metadata
    req_id = metadata.request_id
    if msg_type in [InboxMsgType.MESSAGE, InboxMsgType.RESULT]:
        messages.append({
            "role": "user",
            "content": f"{create_xml(tag=msg_type, target=name,
                                     sender=msg.sender, content=msg.content, )}",
        })
    elif msg_type == InboxMsgType.RELEASE_REQUEST:
        messages.append({
            "role": "user",
            "content": f"{create_xml(tag='TaskAssignment', target=name,
                                     sender=msg.sender, task=msg.content)}"
        })
    # 如果是关机请求，则处理并返回 True
    # 目前只有shutdown approved逻辑，reject逻辑待完善
    elif msg_type == InboxMsgType.SHUTDOWN_REQUEST:
        BUS.send(
            name,
            "lead",
            "Shutting down gracefully.",
            InboxMsgType.SHUTDOWN_RESPONSE,
            metadata={
                "request_id": req_id,
                "approve": True
            },
        )
        return True  # stop the loop

    elif msg_type == InboxMsgType.PLAN_APPROVAL_RESPONSE:
        if metadata.approve:
            text = create_xml(tag="Plan",
                              description="[Plan approved] Proceed with the task. When finished, use submit_result [protocol] to report what you've done.",
                              request_id=req_id)
        else:
            text = create_xml(tag="Plan",
                              description="[Plan rejected]",
                              feedback=msg.content,
                              request_id=req_id)
        messages.append({"role": "user", "content": text})

    return False


def idle_poll(agent_name: str, messages: list,
              role: str = "user") -> AgentStatus:
    """Poll for 60s. Return 'work', 'shutdown', or 'timeout'."""
    for _ in range(IDLE_TIMEOUT // IDLE_POLL_INTERVAL):
        time.sleep(IDLE_POLL_INTERVAL)

        # 1.先查收件箱，如果有消息那么就处理消息
        inbox = BUS.read_inbox(agent_name)
        if inbox:
            for msg in inbox:
                if teammate_handle_message(agent_name, msg, messages):
                    return AgentStatus.SHUTDOWN
            return AgentStatus.WORKING

        # 2.如果收件箱没有消息，则扫描并尝试认领任务去执行
        unclaimed = scan_unclaimed_tasks()
        for task in unclaimed:
            try:
                claim_task(task.id, agent_name)
            except Exception as e:
                print(f"  \033[33m[idle] {agent_name} claim {task.id} failed: "
                      f"{e}\033[0m")
                continue
            content = create_xml(tag="Task",
                                 description="Claimed. Work on it, then call submit_result + complete_task(task_id) to finish.",
                                 task_id=task.id,
                                 owner=agent_name,
                                 subject=task.subject)
            messages.append({"role": "user",
                             "content": content})
            print(f"  \033[32m[idle] {agent_name} auto-claimed: "
                  f"{task.subject}\033[0m")
            return AgentStatus.WORKING
    print(f"  \033[31m[idle] {agent_name} timeout ({IDLE_TIMEOUT}s)\033[0m")
    return AgentStatus.TIMEOUT


def spawn_teammate_thread(
        teammate: str,
        role: str,
        prompt: str,
        tools: list,
        handlers: dict,
) -> str:
    """
    每轮 LLM 调用后进入 idle 轮询，等待 inbox 消息。
    收到 shutdown_request 后回复 shutdown_response 并退出。
    """
    if teammate in active_teammates:
        return f"Teammate '{teammate}' already exists"

    from prompt import build_multi_agent_prompt,build_task_prompt

    system = (
        f"You are '{teammate}', a {role}. "
        f"Use tools to complete tasks.\n"
        f"{build_multi_agent_prompt()}.\n"
        f"{build_task_prompt()}"
    )

    def run() -> None:
        messages = [{"role": "user", "content": prompt}]
        last_msg_len = len(messages)
        while True:
            # ===== work phase =====
            alive = True
            while alive:
                inbox_msgs = BUS.read_inbox(teammate)
                for msg in inbox_msgs:
                    alive = alive and not teammate_handle_message(teammate, msg, messages)
                    # 跳出for循环
                    if not alive: break
                # 跳出while循环
                if not alive: break
                # 如果【消息长度没有发生任何变化】，说明：
                #    - 顶部的收件箱没有塞进任何新的InboxMessage
                #    - 底部的工具执行也没有塞进任何新的tool_result
                # 此时大模型面对的上下文和上一轮一模一样，必须原地等待，防止死循环刷 Token
                if len(messages) == last_msg_len:
                    break
                # 安全切片：取最后 N 条，但保证不以孤立 tool_result 开头
                send = messages[-40:]
                while (len(send) > 1
                       and send[0]["role"] == "user"
                       and isinstance(send[0].get("content"), list)
                       and all(b.get("type") == "tool_result" for b in send[0]["content"] if isinstance(b, dict))):
                    # 消息列表以 tool_result 开头（缺少前一条 assistant 的 tool_use），多取一条
                    send = messages[-(len(send) + 1):]
                try:
                    response = client.messages.create(
                        model=MODEL,
                        system=system,
                        messages=send,
                        tools=tools,
                        max_tokens=8000,
                    )
                except Exception as e:
                    print(f"LLM API Error: {e}, retrying in 3 seconds...")
                    time.sleep(3)
                    continue
                messages.append({
                    "role": "assistant",
                    "content": response.content
                })
                tool_names = [b.name for b in response.content if b.type == "tool_use"]
                print(f"  \033[35m[{teammate}] stop_reason={response.stop_reason}, "
                      f"tools={tool_names}\033[0m")
                # 如果使用了工具，执行后不更新 last_msg_len，让循环自然检测到增长，
                # 给 LLM 一次响应 tool_result 的机会（如 write_file → submit_result 链式调用）。
                if response.stop_reason == "tool_use":
                    results = []
                    for block in response.content:
                        if block.type == "tool_use":
                            output = execute_tool(block, handlers)
                            results.append({
                                "type": "tool_result",
                                "tool_use_id": block.id,
                                "content": str(output),
                            })
                    messages.append({"role": "user", "content": results})
                else:
                    # 仅 end_turn 时更新，之后若无新 inbox 消息则进入 idle
                    last_msg_len = len(messages)
            if not alive: break
            # ===== IDLE phase =====
            idle_result = idle_poll(teammate, messages, role)
            # 超时 or shutdown 时自动关机
            if idle_result == AgentStatus.SHUTDOWN:
                break
            if idle_result == AgentStatus.TIMEOUT:
                break

        summary = "Done."
        for msg in reversed(messages):
            if msg["role"] == "assistant" and isinstance(msg["content"], list):
                for block in msg["content"]:
                    if getattr(block, "type", None) == "text":
                        summary = block.text
                        break
                else:
                    continue
                break
        BUS.send(teammate, "lead", summary, InboxMsgType.RESULT)
        active_teammates.pop(teammate, None)
        (MAILBOX_DIR / f"{teammate}.jsonl").unlink(missing_ok=True)
        print(f"  \033[32m[teammate] {teammate} finished\033[0m")

    active_teammates[teammate] = True
    threading.Thread(target=run, daemon=True).start()
    print(f"  \033[36m[teammate] {teammate} spawned as {role}\033[0m")
    return f"Teammate '{teammate}' spawned as {role}"


def list_teammates() -> list[str]:
    """列出所有队友。"""
    lst = []
    for teammate, alive in active_teammates.items():
        if alive: lst.append(teammate)
    return lst
