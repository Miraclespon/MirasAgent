"""Workspace section."""

from config import WORKDIR


def build(builder, query=None, **_kw) -> str:
    return (
        f"## Workspace\n\n"
        f"Working directory: `{WORKDIR}`\n\n"
        f"Path rules: relative paths are relative to `{WORKDIR}`. "
        f"Use absolute paths for directories outside the workspace."
    )
