from langchain_core.tools import tool

import config as cfg

try:
    from langchain_tavily import TavilySearch
    _tavily = TavilySearch(
        max_results=5, topic="general",
        tavily_api_key=getattr(cfg, "tavily_api_key", getattr(cfg, "api_key", "")),
    )
except Exception:
    _tavily = None


@tool
def web_search(query: str) -> str:
    """Search the web for information."""
    if _tavily is None:
        raise RuntimeError("Web search is not available (Tavily not configured)")
    return str(_tavily.invoke(query))
