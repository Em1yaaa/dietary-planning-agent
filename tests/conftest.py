import os

# Automated tests verify deterministic fallback independently from production strict mode.
os.environ.setdefault("LLM_CONVERSATION_REQUIRED", "false")
os.environ.setdefault("LLM_GENERATE_REPLY", "true")
os.environ.setdefault("LLM_PROVIDER", "local")
