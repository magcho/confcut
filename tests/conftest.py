import copy
import json
import shutil
from pathlib import Path

import pytest

from confcut.project import Project

SAMPLE = Path(__file__).resolve().parent.parent / "examples" / "sample"


def make_project(root, event=None, timetable=None, audio_files=None):
    """event.json / timetable.json を書いて Project を返す（既定は examples/sample の中身）

    サンプルには外部音声 audio.files が書かれているが、既定ではそれを空にして、録画の音声を使うプロジェクトにする。
    外部音声が要るテストだけ audio_files=[...] で明示的に渡す。
    event を渡したときは、その audio.files をそのまま使う（audio_files も渡せばそれで上書きする）。
    """
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    ev = json.loads((SAMPLE / "event.json").read_text()) if event is None else copy.deepcopy(event)
    tt = json.loads((SAMPLE / "timetable.json").read_text()) if timetable is None else timetable
    if event is None or audio_files is not None:
        ev["audio"] = {**(ev.get("audio") or {}), "files": list(audio_files or [])}
    (root / "event.json").write_text(json.dumps(ev, ensure_ascii=False))
    (root / "timetable.json").write_text(json.dumps(tt, ensure_ascii=False))
    return Project(root)


@pytest.fixture
def project(tmp_path):
    """外部音声なしのプロジェクト"""
    return make_project(tmp_path / "proj")


@pytest.fixture
def sample_dir(tmp_path):
    """examples/sample をそのまま（外部音声ありのまま）写したもの"""
    d = tmp_path / "sample"
    shutil.copytree(SAMPLE, d)
    return d
