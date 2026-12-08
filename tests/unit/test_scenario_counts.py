"""Integer scenario fields accept a unitless quantity wrapper or an integral float, and nothing looser."""

import pytest

from qstudio_physics.scenario import ScenarioError, _int


@pytest.mark.parametrize("raw", [2000, 2000.0, {"value": 2000, "unit": ""}, {"value": 2000}, {"value": 2000.0, "unit": "1"}])
def test_count_forms_that_mean_the_same_integer(raw):
    assert _int(raw, "scenario.parameters.max_steps", 1) == 2000


@pytest.mark.parametrize("raw", [2000.5, "2000", True, {"value": 2000, "unit": "s"}, {"value": 2000, "unit": "", "x": 1}, None])
def test_count_forms_still_refused(raw):
    with pytest.raises(ScenarioError, match="expected an integer"):
        _int(raw, "scenario.parameters.max_steps", 1)


def test_range_still_checked_after_unwrapping():
    with pytest.raises(ScenarioError, match="at least 1"):
        _int({"value": 0, "unit": ""}, "scenario.parameters.max_steps", 1)
