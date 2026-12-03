import json
import shutil
from pathlib import Path

import pytest

from confcut.project import Project

SAMPLE = Path(__file__).resolve().parent.parent / "examples" / "sample"


def make_project(root, event=None, timetable=None):
    """event.json / timetable.json を書いて Project を返す（既定は examples/sample の中身）"""
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    ev = json.loads((SAMPLE / "event.json").read_text()) if event is None else event
    tt = json.loads((SAMPLE / "timetable.json").read_text()) if timetable is None else timetable
    (root / "event.json").write_text(json.dumps(ev, ensure_ascii=False))
    (root / "timetable.json").write_text(json.dumps(tt, ensure_ascii=False))
    return Project(root)


@pytest.fixture
def project(tmp_path):
    return make_project(tmp_path / "proj")


@pytest.fixture
def sample_dir(tmp_path):
    d = tmp_path / "sample"
    shutil.copytree(SAMPLE, d)
    return d
