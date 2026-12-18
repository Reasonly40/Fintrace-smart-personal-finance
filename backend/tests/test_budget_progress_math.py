import pytest

from app.modules.budget.enums import ProgressStatus
from app.modules.budget.progress import percent_used, progress_status


@pytest.mark.parametrize(
    ("limit", "spent", "status", "percent"),
    [
        (1_000, 0, ProgressStatus.ON_TRACK, 0),
        (1_000, 799, ProgressStatus.ON_TRACK, 79),
        (1_000, 800, ProgressStatus.WARNING, 80),
        (1_000, 1_000, ProgressStatus.WARNING, 100),
        (1_000, 1_001, ProgressStatus.EXCEEDED, 100),
        (1_000, 2_500, ProgressStatus.EXCEEDED, 250),
        (999_999_999_999_999, 800_000_000_000_000, ProgressStatus.WARNING, 80),
    ],
)
def test_status_and_percent(limit, spent, status, percent):
    assert progress_status(spent, limit) is status
    assert percent_used(spent, limit) == percent