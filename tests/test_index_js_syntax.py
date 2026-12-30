"""Guard: the inline script in index.html must parse (catches duplicate declarations)."""
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from tests.conftest import ROOT


def test_index_inline_js_parses():
    node = shutil.which("node")
    if not node:
        pytest.skip("node not installed")
    html = (Path(ROOT) / "web" / "static" / "index.html").read_text()
    scripts = re.findall(r"<script>(.*?)</script>", html, re.S)
    assert scripts, "no inline script found"
    with tempfile.NamedTemporaryFile("w", suffix=".js", delete=False) as f:
        f.write("\n".join(scripts))
        path = f.name
    try:
        r = subprocess.run([node, "--check", path], capture_output=True, text=True)
    finally:
        Path(path).unlink(missing_ok=True)
    assert r.returncode == 0, f"index.html script has a syntax error:\n{r.stderr}"
