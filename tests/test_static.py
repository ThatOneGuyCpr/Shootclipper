"""Mistakes that only show up when a screen or button is used: caught here without using them."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
JS = (ROOT / "web" / "app.js").read_text(encoding="utf-8")
HTML = (ROOT / "web" / "index.html").read_text(encoding="utf-8")


def test_every_call_from_the_page_exists():
    api = (ROOT / "clipper" / "api.py").read_text(encoding="utf-8")
    exposed = set(re.findall(r"@exposed\n    def (\w+)", api))
    assert not set(re.findall(r'call\("(\w+)"', JS)) - exposed


def test_every_element_the_script_looks_up_exists():
    ids = set(re.findall(r'id="(\w+)"', HTML + JS))
    assert not set(re.findall(r'\$\("#(\w+)[" ]', JS)) - ids


@pytest.mark.skipif(not shutil.which("ruff"), reason="ruff not installed")
def test_no_undefined_names():
    """A missing import breaks a button only when it's pressed."""
    p = subprocess.run(["ruff", "check", str(ROOT / "clipper"), str(ROOT / "app.py"), "--select", "F821,F811,E9",
                        "--output-format", "concise"], capture_output=True, text=True)
    assert p.returncode == 0, p.stdout
