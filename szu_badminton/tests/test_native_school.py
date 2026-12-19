import pytest


def test_native_ime_replacement_is_bounded_and_requires_a_monotonic_sequence():
    from utils.school_login import validate_action
    validate_action({'kind':'replace','field':'focused','value':'offline text','seq':1},1440,920)
    for value in ({'kind':'replace','field':'x','value':'x','seq':-1},
                  {'kind':'replace','field':'x','value':'x'*3000,'seq':2}):
        with pytest.raises(ValueError):validate_action(value,1440,920)
