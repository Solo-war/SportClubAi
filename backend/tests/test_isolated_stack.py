import importlib.util
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("isolated_stack", Path(__file__).parents[2] / "scripts/isolated_stack.py")
stack = importlib.util.module_from_spec(spec)
spec.loader.exec_module(stack)


def test_live_guard_rejects_non_test_project_and_accepts_owned_project():
    project = "sportclubai-audit-test-check"
    marker = "a" * 32
    volume = project + "_clients_data"
    with patch.object(stack, "project_resources", return_value=([], [], [volume])), patch.object(
        stack, "docker", return_value=['{"org.sportclubai.audit-test": "' + marker + '", "com.docker.compose.project": "' + project + '"}']
    ):
        assert stack.verify(project, marker)
        assert not stack.verify(project, "b" * 32)
        assert not stack.verify("sportclubai", marker)


def test_harness_never_removes_unowned_volume():
    project = "sportclubai-audit-test-check"
    with patch.object(stack, "docker", return_value=['{}']):
        assert not stack.owned_volumes(project, "a" * 32, [project + "_clients_data"])
        assert not stack.owned_volumes(project, "a" * 32, ["another_project_clients_data"])
