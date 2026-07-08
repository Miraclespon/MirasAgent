"""Remove file tool — 删除文件或目录,风险 L3,删除前自动快照。"""

import shutil
from pydantic import BaseModel, Field
from .base import BaseTool, ToolResult
from .utils import safe_path


class RemoveFileArgs(BaseModel):
    path: str = Field(description="文件或目录路径(相对 WORKDIR)")
    recursive: bool = Field(
        default=False,
        description="删除目录时必须为 True(文件可忽略)。默认 False 防止误删。",
    )


class RemoveFileTool(BaseTool):
    name = "remove_file"
    description = (
        "Delete a file or directory inside the workspace. "
        "A checkpoint of the target is saved BEFORE deletion so it can be rolled back. "
        "Directories require recursive=True."
    )
    args_schema = RemoveFileArgs
    risk_level: int = 3
    checkpointable: bool = True

    def validate_args(self, **kwargs) -> str | None:
        path = kwargs.get("path", "").strip()
        if not path:
            return "path is required"
        try:
            safe_path(path)
        except ValueError as e:
            return str(e)
        return None

    def before_execute(self, **kwargs) -> ToolResult | None:
        ret = super().before_execute(**kwargs)
        if ret:
            return ret
        from checkpoint.manager import save_checkpoint
        path = kwargs.get("path", "")
        if path:
            try:
                file_path = safe_path(path)
            except ValueError:
                return None
            if file_path.exists():
                save_checkpoint(path)
        return None

    def execute(self, path: str, recursive: bool = False) -> ToolResult:
        try:
            target = safe_path(path)
        except ValueError as e:
            return ToolResult.fail(str(e))

        if not target.exists():
            return ToolResult.fail(f"Path does not exist: {path}")

        try:
            if target.is_dir():
                if not recursive:
                    return ToolResult.fail(
                        f"'{path}' is a directory. Set recursive=True to delete a directory and its contents."
                    )
                shutil.rmtree(target)
                kind = "directory"
            else:
                target.unlink()
                kind = "file"
        except Exception as e:
            return ToolResult.fail(f"Failed to delete {path}: {e}")

        print(f"  \033[33m[remove] deleted {kind}: {path}\033[0m")
        return ToolResult.success(f"Deleted {kind}: {path}")
