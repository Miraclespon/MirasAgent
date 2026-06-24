import json
import random
import threading
import time

from anthropic.types import stop_reason
from jupyter_server.services import shutdown
from openai.resources.skills.versions import content

from config import MAILBOX_DIR, MODEL, active_teammates, client
from protocol import InboxMessage, InboxMetadata, PendingRequest
from protocol_types import InboxMsgStatus, InboxMsgType, response_type_of
from utils import create_xml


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
        print(
            f"  \033[33m[bus] {msg.sender} -> {msg.target}: "
            f"{msg.content[:50]}\033[0m"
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
        print(
            f"  \033[33m[bus] {from_agent} -> {to_agent}: "
            f"{content[:50]}\033[0m"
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


def lead_handle_messages(route_protocol: bool) -> list[str]:
    """Lead 统一消费收件箱，路由协议消息，返回可注入上下文的摘要行列表。"""
    msgs = BUS.read_inbox("lead")
    lines: list[str] = []
    if route_protocol:
        for msg in msgs:
            req_id = msg.metadata.request_id
            sender = msg.sender

            if msg.msg_type == InboxMsgType.RESULT:
                lines.append(f"[teammate {sender}] "
                             f"{create_xml(tag='Result', content=msg.content)}")

            elif msg.msg_type == InboxMsgType.MESSAGE:
                lines.append(f"[teammate {sender}] "
                             f"{create_xml(tag='Message', content=msg.content)}")
            if req_id:
                continue
            elif msg.msg_type == InboxMsgType.SHUTDOWN_RESPONSE:
                resolve_request(BUS, msg.msg_type, req_id, msg.metadata.approve)
                active_teammates[sender] = not msg.metadata.approve
                lines.append(f"[system] "
                             f"{create_xml(tag=msg.msg_type, teammate=sender, 
                                           content=msg.content, approved=msg.metadata.approve,
                             )}")
            elif msg.msg_type == InboxMsgType.PLAN_APPROVAL_REQUEST:
                BUS.pending_requests[req_id] = PendingRequest(msg=msg)
                lines.append(
                    f"[teammate {sender}]:"
                    f"{create_xml(
                        tag='Plan',
                        description="Plan needs review.Use tool review_plan to respond.",
                        request_id=req_id,
                        content=msg.content
                    )}"
                )

            elif msg.msg_type == InboxMsgType.PERMISSION_REQUEST:
                BUS.pending_requests[req_id] = PendingRequest(msg=msg)
                lines.append(
                    f"[{sender} requested permission] "
                    f"{create_xml(tag='Permission', content=msg.content, request_id=req_id)}")

            elif msg.msg_type == InboxMsgType.IDLE_NOTIFICATION:
                lines.append(f"[system] {sender} is idle")

        return lines


def teammate_handle_message(name: str, msg: InboxMessage, messages: list) -> bool:
    """处理收件箱中的一条消息，返回 True 表示队友应停止循环。"""
    msg_type = msg.msg_type
    metadata = msg.metadata
    req_id = metadata.request_id
    if msg_type in [InboxMsgType.MESSAGE, InboxMsgType.RESULT]:
        messages.append({
            "role": "user",
            "content": f"{create_xml(tag=msg_type, target=name,
                                     sender=msg.sender, content=msg.content, )}",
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
                              description="[Plan approved]  Proceed with the task.",
                              request_id=req_id)
        else:
            text = create_xml(tag="Plan",
                              description="[Plan rejected]",
                              feedback=msg.content,
                              request_id=req_id)
        messages.append({"role": "user", "content": text})

    return False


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

    system = (f"You are '{teammate}', a {role}. "
              f"Use tools to complete tasks. "
              f"Check inbox for protocol messages (shutdown_request, etc).")

    def run() -> None:
        messages = [{"role": "user", "content": prompt}]
        last_msg_len = len(messages)  # 记录当前消息长度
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
                time.sleep(1)
                continue
            try:
                response = client.messages.create(
                    model=MODEL,
                    system=system,
                    messages=messages[-20:],
                    tools=tools,
                    max_tokens=8000,
                )
            except Exception as e:
                print(f"LLM API Error: {e}, retrying in 3 seconds...")
                time.sleep(3)
                # 发生异常时，强制重置状态，防止死循环
                _stop_reason = None
                continue
            messages.append({
                "role": "assistant",
                "content": response.content
            })
            # 如果 使用了工具，则处理结果
            if response.stop_reason == "tool_use":
                results = []
                for block in response.content:
                    if block.type == "tool_use":
                        handler = handlers.get(block.name)
                        output = handler.invoke(block.input) if handler else "Unknown"
                        results.append({
                            "type": "tool_result",
                            "tool_use_id": block.id,
                            "content": str(output),
                        })
                messages.append({"role": "user", "content": results})
            # 更新消息长度
            last_msg_len = len(messages)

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
