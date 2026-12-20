import subprocess
from unittest.mock import patch

from app.indexing_service import index_repository


def test_index_repository_timeout_returns_failure():
    with patch(
        "app.indexing_service.subprocess.run",
        side_effect=subprocess.TimeoutExpired(["codebase-memory-mcp"], 120),
    ) as mock_run:
        result = index_repository("/tmp/repo")

    assert mock_run.call_args.kwargs["timeout"] == 120
    assert result == {
        "success": False,
        "error": "Indexing timed out after 120 seconds",
    }
