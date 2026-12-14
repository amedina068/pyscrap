import pytest

# Show the values of a failed golden check, not a bare AssertionError.
pytest.register_assert_rewrite("compat.compat_check")
