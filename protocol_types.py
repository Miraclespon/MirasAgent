from enum import Enum


class InboxMsgType(str, Enum):
    """收件箱消息类型。"""
    MESSAGE = "message"  # 普通文本消息
    RESULT = "result"  # 队友完成后的最终摘要
    # ---- 关机协议 ----
    SHUTDOWN_REQUEST = "shutdown_request"  # Lead → 队友：请求关机
    SHUTDOWN_RESPONSE = "shutdown_response"  # 队友 → Lead：确认/拒绝关机
    SHUTDOWN_APPROVED = "shutdown_approved"  # 队友 → Lead：确认关机
    SHUTDOWN_REJECTED = "shutdown_rejected"  # 队友 → Lead：拒绝关机
    # ---- 请求 ----
    RELEASE_REQUEST = "release_request"  # 发布一个请求
    # ---- 计划审批 ----
    PLAN_APPROVAL_REQUEST = "plan_approval_request"  # 队友 → Lead：提交计划待审
    PLAN_APPROVAL_RESPONSE = "plan_approval_response"  # Lead → 队友：审批计划
    # ---- 权限 ----
    PERMISSION_REQUEST = "permission_request"  # 队友 → Lead：请求操作审批
    PERMISSION_RESPONSE = "permission_response"  # Lead → 队友：审批结果
    # ---- 其他 ----
    IDLE_NOTIFICATION = "idle_notification"  # 队友 → Lead：进入空闲
    TASK_ASSIGNMENT = "task_assignment"  # Lead → 队友：分配任务
    TEAM_PERMISSION_UPDATE = "team_permission_update"  # Lead → 队友：广播权限变更
    MODE_SET_REQUEST = "mode_set_request"  # Lead → 队友：修改权限模式
    TEAMMATE_TERMINATED = "teammate_terminated"  # 系统通知：队友被移除


# 请求 → 对应的响应消息类型
_REQUEST_RESPONSE: dict["InboxMsgType", "InboxMsgType"] = {
    InboxMsgType.SHUTDOWN_REQUEST: InboxMsgType.SHUTDOWN_RESPONSE,
    InboxMsgType.PLAN_APPROVAL_REQUEST: InboxMsgType.PLAN_APPROVAL_RESPONSE,
    InboxMsgType.PERMISSION_REQUEST: InboxMsgType.PERMISSION_RESPONSE,
}


def response_type_of(request_type: InboxMsgType) -> InboxMsgType | None:
    """由请求消息类型推导期望的响应消息类型。"""
    return _REQUEST_RESPONSE.get(request_type)


class InboxMsgStatus(str, Enum):
    """协议请求的审批状态。"""
    PENDING = "pending"  # 待处理
    APPROVED = "approved"  # 已批准
    REJECTED = "rejected"  # 已拒绝


class AgentStatus(str, Enum):
    """队友状态。"""
    IDLE = "idle"  # 空闲
    WORKING = "working"  # 工作中
    TERMINATED = "terminated"  # 已被移除
    SHUTDOWN = "shutdown"  # 关机
    TIMEOUT = "timeout"  # 超时
