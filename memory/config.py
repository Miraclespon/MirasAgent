"""Compression thresholds — all tunables in one place."""

# L1: tool_result_budget
TOOL_RESULT_BUDGET_BYTES = 200_000   # max total tool_result size in latest user msg
PERSIST_THRESHOLD = 30_000           # min size to bother persisting to disk
PERSIST_PREVIEW_CHARS = 2000         # preview chars in persisted-output marker

# L2: compress_turn_to_text_only
MAX_TOOL_RESULTS_BEFORE_L2 = 20      # trigger L2 when total tool_results > this

# L3: trim_summarize_inject
MAX_TURNS = 30                       # trigger L3 when turn count > this
TOKEN_RATIO = 0.8                    # trigger L3 when tokens > 80% of model window
RETENTION_RATIO = 0.3                # keep messages up to 30% of window
MIN_TRIM_TURNS = 3                   # don't bother if trimmed turns < 3
MIN_KEEP_TURNS = 2                   # fall back to L2 if kept turns < 2
TRIM_TEXT_LIMIT = 80_000             # max chars sent to summarizer LLM

# Emergency
MAX_REACTIVE_RETRIES = 3             # max retries after overflow
REACTIVE_KEEP_TURNS = 5              # turns to keep in emergency mode
