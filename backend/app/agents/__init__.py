"""LLM agents (PydanticAI on local Ollama)."""
import os

# Keep PydanticAI's startup banner/update check out of logs and test output.
os.environ.setdefault("PYDANTIC_AI_NO_BANNER", "1")
os.environ.setdefault("PYDANTIC_AI_NO_VERSION_CHECK", "1")
