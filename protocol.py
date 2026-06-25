from pyarrow._dataset import Dataset

from protocol_types import InboxMsgType, InboxMsgStatus, response_type_of
from attr import dataclass


@dataclass
class InboxMetadata:
    """收件箱消息元数据，用于协议请求/响应的关联。"""
    request_id: str = ""   # 请求 ID，关联请求与响应
    approve: bool = False  # 审批结果（仅响应消息使用）
    summary: str = ""      # 结果摘要（仅 RESULT 消息使用）

    def to_dict(self) -> dict:
        d = {"request_id": self.request_id, "approve": self.approve}
        if self.summary:
            d["summary"] = self.summary
        return d

    @classmethod
    def from_dict(cls, d: dict | None) -> "InboxMetadata":
        if d is None:
            return cls()
        return cls(
            request_id=d.get("request_id", ""),
            approve=d.get("approve", False),
            summary=d.get("summary", ""),
        )


@dataclass
class InboxMessage:
    """收件箱消息。对应 .jsonl 文件中的一行 JSON。"""
    sender: str                              # 发送方
    target: str                              # 接收方
    content: str                             # 消息正文
    msg_type: InboxMsgType = InboxMsgType.MESSAGE  # 消息类型
    metadata: InboxMetadata = InboxMetadata()      # 协议元数据
    ts: float = 0.0                          # 时间戳

    def to_dict(self) -> dict:
        """转为 JSON 行格式的字典（key 使用 from/to/type）。"""
        d = {
            "from": self.sender,
            "to": self.target,
            "content": self.content,
            "type": self.msg_type.value,
            "ts": self.ts,
        }
        if self.metadata.request_id:
            d["metadata"] = self.metadata.to_dict()
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "InboxMessage":
        """从 JSON 解析出的字典构造 InboxMessage。"""
        return cls(
            sender=d.get("from", ""),
            target=d.get("to", ""),
            content=d.get("content", ""),
            msg_type=InboxMsgType(d.get("type", "message")),
            metadata=InboxMetadata.from_dict(d.get("metadata")),
            ts=d.get("ts", 0.0),
        )

@dataclass
class PendingRequest:
    """待处理的协议请求。只有 request 消息会存入 pending_requests。"""
    msg: InboxMessage                              # 原始请求消息
    status: InboxMsgStatus = InboxMsgStatus.PENDING  # 审批状态
