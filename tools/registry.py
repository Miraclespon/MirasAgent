from langchain_core.tools import BaseTool


class ToolRegistry:
    def __init__(self):
        self._tools: dict[str, BaseTool] = {}
        self._sources: dict[str, str] = {}

    def register(self, tool: BaseTool, source: str = "builtin") -> None:
        self._tools[tool.name] = tool
        self._sources[tool.name] = source

    def get(self, name: str) -> BaseTool | None:
        return self._tools.get(name)

    def list_all(self) -> list[BaseTool]:
        return list(self._tools.values())

    def list_by_source(self, source: str) -> list[BaseTool]:
        return [t for name, t in self._tools.items() if self._sources.get(name) == source]

    def to_openai_schema(self) -> list[dict]:
        result = []
        for t in self._tools.values():
            schema = {
                "name": t.name,
                "description": t.description,
                "parameters": t.args_schema,
            }
            result.append(schema)
        return result

    def __len__(self) -> int:
        return len(self._tools)

    def __contains__(self, name: str) -> bool:
        return name in self._tools
