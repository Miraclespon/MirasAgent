import config.search_config as sch_cfg
from langchain_tavily import TavilySearch

web_search = TavilySearch(
    max_results=5,
    topic="general",
    tavily_api_key=sch_cfg.api_key,
)
