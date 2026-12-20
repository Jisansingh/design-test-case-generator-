import os
from pathlib import Path

WORKSPACE_DIR = Path(os.getenv("WORKSPACE_DIR", "workspace"))
LOGS_DIR = Path(os.getenv("LOGS_DIR", "logs"))
GROQ_MODEL_DEFAULT = "openai/gpt-oss-20b"


def get_groq_model() -> str:
    """Return the configured Groq model, defaulting to the supported GPT-OSS model."""
    return os.getenv("GROQ_MODEL") or GROQ_MODEL_DEFAULT


LLM_TEMPERATURE = 0.5
CRASH_TEMPERATURE = 0.3
SUPPORTED_LANGUAGES = {"c", "cpp", "python", "java", "javascript", "react"}
CORS_ORIGINS = ["http://localhost:5173", "http://localhost:5175"]

MAX_UPLOAD_SIZE = 100 * 1024 * 1024  # 100 MB
MAX_EXTRACTED_SIZE = 200 * 1024 * 1024  # 200 MB expanded
MAX_ZIP_MEMBERS = 5000
MAX_COMPRESSION_RATIO = 200

REPOSITORY_IGNORE_DIRS: set[str] = {
    ".git",
    "node_modules",
    "dist",
    "build",
    "coverage",
    "__pycache__",
    "venv",
    ".venv",
    ".idea",
    ".vscode",
    ".DS_Store",
}
