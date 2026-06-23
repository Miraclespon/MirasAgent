from pathlib import Path

from langchain_core.tools import BaseTool as LCBaseTool

from tools.file_ops import read_file, write_file, edit_file
from tools.search import web_search
from tools.bash_tool import create_bash_tool
from tools.ls_tool import create_ls_tool
from tools.web_fetch_tool import create_web_fetch_tool

WORKDIR = Path.cwd()

_all_tools = [
    create_bash_tool(str(WORKDIR)),
    create_ls_tool(str(WORKDIR)),
    create_web_fetch_tool(str(WORKDIR)),
    read_file,
    write_file,
    edit_file,
    web_search,
]

TOOLS = []
for t in _all_tools:
    schema = (
        t.args_schema.model_json_schema()
        if hasattr(t.args_schema, "model_json_schema")
        else t.args_schema.schema()
    )
    TOOLS.append({"name": t.name, "description": t.description, "input_schema": schema})

TOOL_HANDLERS = {t.name: t.invoke for t in _all_tools}

__all__ = ["WORKDIR", "TOOLS", "TOOL_HANDLERS", "read_file", "write_file", "edit_file",
           "web_search", "create_bash_tool", "create_ls_tool", "create_web_fetch_tool"]
