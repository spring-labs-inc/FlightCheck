import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "workflow/scripts"))
import flight_metrics as metrics


def selected_task(path):
    path.write_text(json.dumps({"scope": "selected", "candidate": "current",
                                "checkout_binding": {"registry": "fixture", "flight": "fixture"}}))


def test_supported_handoff_evidence_location_retains_metrics(tmp_path, monkeypatch):
    monkeypatch.setattr(metrics, "association", lambda task: {})
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    root = tmp_path / "evidence"
    root.mkdir(mode=0o700)
    task = root / "task.json"
    selected_task(task)
    alias = tmp_path / "evidence-alias"
    alias.symlink_to(root, target_is_directory=True)
    with metrics.track_handoff(["preflight", "--task", str(alias / "task.json")]):
        pass
    with metrics.track_handoff(["refresh", "--task", str(task), "--evidence-dir", str(alias)]):
        pass
    assert (root / metrics.SUMMARY).is_file()
    assert [row["operation"] for row in metrics.events(root, [])] == ["preflight", "refresh"]
    inside = project / "private"
    inside.mkdir(mode=0o700)
    selected_task(inside / "task.json")
    with metrics.track_handoff(["preflight", "--task", str(inside / "task.json")]):
        pass
    assert not (inside / metrics.EVENTS).exists()
