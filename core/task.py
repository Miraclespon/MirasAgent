from __future__ import annotations
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Dict, Any, List


class TaskType(Enum):
    """表示不同类型任务的枚举。"""
    TEXT = "text"
    IMAGE = "image"
    VIDEO = "video"
    AUDIO = "audio"
    FILE = "file"
    MIXED = "mixed"


class TaskStatus(Enum):
    """表示任务状态的枚举。"""
    INIT = "init"  # 初始状态
    PROCESSING = "processing"  # 进行中
    COMPLETED = "completed"  # 已完成
    FAILED = "failed"  # 失败


@dataclass
class Task:
    """
    表示需要由 agent 处理的任务。

    属性：
        id: 任务的唯一标识符
        content: 任务的主要文本内容
        type: 任务的类型
        status: 任务的当前状态
        created_at: 任务创建时的时间戳
        updated_at: 任务最后更新时的时间戳
        metadata: 任务的附加元数据
        images: 图像 URL 列表或 base64 编码的图像
        videos: 视频 URL 列表
        audios: 音频 URL 列表或 base64 编码的音频
        files: 文件 URL 或路径列表
    """
    id: str = field(default_factory=lambda: str(uuid.uuid4()))
    content: str = ""
    type: TaskType = TaskType.TEXT
    status: TaskStatus = TaskStatus.INIT
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)
    metadata: Dict[str, Any] = field(default_factory=dict)

    # 媒体内容
    images: List[str] = field(default_factory=list)
    videos: List[str] = field(default_factory=list)
    audios: List[str] = field(default_factory=list)
    files: List[str] = field(default_factory=list)

    def __init__(self, content: str = "", **kwargs):
        """
        使用内容和可选关键字参数初始化 Task。

        参数：
            content: 任务的文本内容
            **kwargs: 要设置的其他属性
        """
        self.id = kwargs.get('id', str(uuid.uuid4()))
        self.content = content
        self.type = kwargs.get('type', TaskType.TEXT)
        self.status = kwargs.get('status', TaskStatus.INIT)
        self.created_at = kwargs.get('created_at', time.time())
        self.updated_at = kwargs.get('updated_at', time.time())
        self.metadata = kwargs.get('metadata', {})
        self.images = kwargs.get('images', [])
        self.videos = kwargs.get('videos', [])
        self.audios = kwargs.get('audios', [])
        self.files = kwargs.get('files', [])

    def get_text(self) -> str:
        """
        获取任务的文本内容。

        返回：
            文本内容
        """
        return self.content

    def update_status(self, status: TaskStatus) -> None:
        """
        更新任务的状态。

        参数：
            status: 新状态
        """
        self.status = status
        self.updated_at = time.time()