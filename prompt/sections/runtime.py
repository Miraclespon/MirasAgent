"""Runtime info section."""

from datetime import datetime


def build(builder, query=None, **_kw) -> str:
    now = datetime.now()
    model = builder._providers.get("model", "unknown")
    return (
        f"## Runtime\n\n"
        f"Current time: {now.strftime('%Y-%m-%d %H:%M:%S')} ({now.strftime('%A')})\n"
        f"Model: {model}"
    )
