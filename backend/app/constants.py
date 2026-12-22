"""Shared constants that are part of the API/UX contract."""

REFUSAL_MESSAGE = "I could not find enough evidence in this notebook to answer that."

# M2 study loop enums shared by request schemas, services, and tests.
QUIZ_DIFFICULTIES = ("easy", "medium", "hard")

# M2 study agent constants (shared by config fallbacks, runner, and tests).
AGENT_PROMPT_VERSION = "m2-agent-v1"
AGENT_MAX_TOOL_CALLS_PER_TURN = 4
MAX_ANSWER_CHARS = 6000
MAX_STAGED_CHUNK_CHARS = 1200
MAX_REVIEW_ANSWER_CHARS = 2000
MAX_NOTE_CHARS = 4000
