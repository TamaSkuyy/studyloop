"""The StudyLoop study agent harness (M2).

A single bounded, traced agent loop over the learner's notebook: it searches
sources, answers with validated citations, generates quizzes and flashcards,
grades learner-supplied answers, reads progress, and proposes study plans.
See ``docs/AGENT.md`` for the contract and ``runner.py`` for the loop.
"""

from app.agent.prompts import AGENT_PROMPT_VERSION

__all__ = ["AGENT_PROMPT_VERSION"]
