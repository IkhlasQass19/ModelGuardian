import pytest

from scripts.incidents import detector_benchmark, rehearse


def test_detector_rehearsal_windows():
    result = detector_benchmark()
    assert result["true_positive"] == result["true_negative"] == 12
    assert result["false_positive"] == result["false_negative"] == 0


@pytest.mark.parametrize(
    ("name", "terminal", "actor"),
    [
        ("covariate_shift", "promoted", "rehearsal-operator"),
        ("reversed_labels", "rejected", "evaluator"),
        ("candidate_errors", "rolled_back", "controller"),
        ("candidate_latency", "rolled_back", "controller"),
    ],
)
def test_rehearsal_uses_the_application_and_ignores_external_settings(name, terminal, actor, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://unused.invalid/unreachable")
    monkeypatch.setenv("MLFLOW_TRACKING_URI", "http://unused.invalid/unreachable")
    result = rehearse(name)
    assert result["expected_route_verified"]
    assert result["terminal"] == terminal
    assert {"action": terminal, "actor": actor} in result["audit"]
    if terminal == "rejected":
        assert "performance_degradation" in result["alerts"]
    else:
        assert result["canary_samples"] >= 6
    if terminal == "promoted":
        assert result["post_promotion_operator_rollback_verified"]
