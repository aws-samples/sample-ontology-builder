import pytest

from .monthly_registration import check_registration


@pytest.mark.parametrize("june_count", [37, 727])
def test_registered_family_keeps_confirmation_edits_metrics_and_answers(june_count):
    check_registration(june_count)
