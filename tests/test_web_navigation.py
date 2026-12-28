"""Cull double-click and the sidebar tabs, tested by running the real app.js in Node on a fake DOM."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

import accurova_platinum

NODE = shutil.which("node")
APP_JS = Path(accurova_platinum.__file__).parent / "web" / "app.js"
HARNESS = Path(__file__).with_name("web_harness.mjs")

pytestmark = pytest.mark.skipif(NODE is None, reason="Node is not installed")


def run(scenario: str) -> dict:
    r = subprocess.run([NODE, str(HARNESS), str(APP_JS), scenario], capture_output=True, encoding="utf-8", timeout=60)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_double_click_in_cull_opens_that_photo_in_develop():
    assert run("dblclick")["hash"] == "#/develop/A/A-a3"


def test_cull_click_focus_and_selection():
    r = run("selection")
    assert r["click"] == {"focus": [1], "selected": []}
    assert r["shift"] == {"focus": [3], "selected": [1, 2, 3]}
    assert r["ctrl"] == {"focus": [2], "selected": [1, 3]}
    # Two quick Ctrl+clicks toggle the photo twice; they do not leave the grid.
    assert r["ctrlDouble"] == {"focus": [0], "selected": [1, 3], "hash": "#/cull/A"}
    assert r["clear"] == {"focus": [0], "selected": []}


def test_develop_tab_follows_the_open_project():
    r = run("nav")
    assert r["none"]["develop"] == "#/projects"
    for page in ("#/cull/A", "#/cull/B", "#/people/A", "#/deliver/B", "#/develop/A"):
        project = page[-1]
        assert r[page]["develop"] == f"#/develop/{project}", page
        assert r[page]["stored"] == project, page


def test_develop_tab_falls_back_to_projects_when_the_last_project_was_deleted():
    assert run("deleted") == {"develop": "#/projects", "stored": None, "hash": "#/projects"}


def test_a_bad_link_does_not_forget_the_last_project():
    assert run("badlink") == {"develop": "#/develop/A", "stored": "A", "hash": "#/develop/gone"}
