import os

from langchain_core.tools import tool


def create_ls_tool(cwd: str = ""):
    _cwd = cwd or os.getcwd()

    @tool
    def ls(path: str = ".", limit: int = 500) -> str:
        """List directory contents, sorted alphabetically.

        Args:
            path: Directory to list (default: current directory)
            limit: Max entries to return (default: 500)
        """
        absolute = os.path.abspath(os.path.join(_cwd, path))

        if not os.path.exists(absolute):
            raise FileNotFoundError(f"Path not found: {path}")
        if not os.path.isdir(absolute):
            raise NotADirectoryError(f"Not a directory: {path}")

        try:
            entries = sorted(os.listdir(absolute), key=str.lower)
        except PermissionError:
            raise PermissionError(f"Permission denied: {path}")

        results = []
        for entry in entries[:limit]:
            full = os.path.join(absolute, entry)
            try:
                results.append(entry + "/" if os.path.isdir(full) else entry)
            except Exception:
                continue
        if not results:
            return "(empty directory)"
        return "\n".join(results)

    return ls
