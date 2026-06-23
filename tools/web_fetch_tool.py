import os
import re
import uuid
from urllib.parse import urlparse

import requests
from langchain_core.tools import tool

DEFAULT_TIMEOUT = 30


def create_web_fetch_tool(cwd: str = ""):
    _cwd = cwd or os.getcwd()

    @tool
    def web_fetch(url: str) -> str:
        """Fetch content from a URL. Extracts readable text from web pages. Downloads PDF/Word/Excel/PPT files.

        Args:
            url: HTTP/HTTPS URL to fetch
        """
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https"):
            raise ValueError("Invalid URL: scheme must be http or https")

        try:
            resp = requests.get(url, timeout=DEFAULT_TIMEOUT, allow_redirects=True,
                                headers={"User-Agent": "Mozilla/5.0"})
            resp.raise_for_status()
        except requests.Timeout:
            raise TimeoutError(f"Request timed out after {DEFAULT_TIMEOUT}s")
        except requests.HTTPError as e:
            raise RuntimeError(f"HTTP {e.response.status_code}")

        content_type = resp.headers.get("Content-Type", "")
        if "text/html" in content_type:
            resp.encoding = resp.apparent_encoding or "utf-8"
            html = resp.text
            title = _extract_title(html)
            text = _extract_text(html)
            return f"Title: {title}\n\n{text}"

        tmp_dir = os.path.join(_cwd, "tmp")
        os.makedirs(tmp_dir, exist_ok=True)
        filename = f"{uuid.uuid4().hex[:8]}_{os.path.basename(parsed.path) or 'download'}"
        local_path = os.path.join(tmp_dir, filename)
        with open(local_path, "wb") as f:
            f.write(resp.content)
        return f"Downloaded to {local_path} ({len(resp.content)} bytes)"

    return web_fetch


def _extract_title(html: str) -> str:
    match = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
    return match.group(1).strip() if match else "Untitled"


def _extract_text(html: str) -> str:
    text = re.sub(r"<script[^>]*>.*?</script>", "", html, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<style[^>]*>.*?</style>", "", text, flags=re.IGNORECASE | re.DOTALL)
    text = re.sub(r"<[^>]+>", "", text)
    text = text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
    text = text.replace("&quot;", '"').replace("&#39;", "'").replace("&nbsp;", " ")
    text = re.sub(r"[^\S\n]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return "\n".join(line.strip() for line in text.splitlines() if line.strip())
