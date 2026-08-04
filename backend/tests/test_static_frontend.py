from __future__ import annotations

from pathlib import Path
import shutil
import subprocess

import pytest


def test_experiment_console_escapes_untrusted_api_text() -> None:
    node = shutil.which("node")
    if node is None:
        pytest.skip("node is required for static frontend security tests")

    app_js = Path(__file__).parents[1] / "app" / "static" / "experimentops.js"
    source = app_js.read_text(encoding="utf-8")
    escape_function = source[source.index("function escapeHtml") : source.index("function headers")]
    script = (
        escape_function
        + "\n"
        + "const output = escapeHtml(`<script>alert('xss') & \\\"quoted\\\"</script>`);\n"
        + "if (output.includes('<script>')) throw new Error(output);\n"
        + "if (!output.includes('&lt;script&gt;')) throw new Error(output);\n"
        + "if (!output.includes('&amp;')) throw new Error(output);\n"
        + "if (!output.includes('&quot;quoted&quot;')) throw new Error(output);\n"
    )

    result = subprocess.run([node, "-e", script], capture_output=True, text=True, check=False)

    assert result.returncode == 0, result.stderr or result.stdout
