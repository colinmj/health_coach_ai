"""ProfileUpdate.height_cm validation: height is stored in cm only (no DB needed)."""

import pytest
from pydantic import ValidationError

from api.routers.profile import ProfileUpdate


@pytest.mark.parametrize("cm", [100, 177.8, 250, None])
def test_valid_heights_accepted(cm):
    assert ProfileUpdate(height_cm=cm).height_cm == cm


@pytest.mark.parametrize("cm", [70, 99.9, 250.1, 0, -5])
def test_out_of_range_heights_rejected(cm):
    # 70 is the classic bug: 5'10" entered as inches and sent as cm
    with pytest.raises(ValidationError, match="height_cm must be between 100 and 250"):
        ProfileUpdate(height_cm=cm)


def test_other_fields_unaffected():
    assert ProfileUpdate(name="x").height_cm is None
