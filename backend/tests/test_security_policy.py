import pytest
from pydantic import ValidationError

from app.core.config import Settings

WEAK = {"argon2_time_cost": 1, "argon2_memory_cost": 8}
STRONG = {
    "argon2_time_cost": 3,
    "argon2_memory_cost": 65_536,
    "argon2_parallelism": 4,
}


def build(env, **overrides):
    return Settings(
        _env_file=None, app_env=env, secret_key="k" * 40, **overrides
    )


def test_production_defaults_meet_the_owasp_minimums():
    fields = Settings.model_fields

    assert fields["argon2_memory_cost"].default >= 19_456
    assert fields["argon2_time_cost"].default >= 2
    assert fields["argon2_parallelism"].default >= 1


@pytest.mark.parametrize("env", ["production", "staging"])
def test_weak_hashing_is_rejected_outside_development(env):
    with pytest.raises(ValidationError):
        build(env, **WEAK)


@pytest.mark.parametrize("env", ["development", "test"])
def test_weak_hashing_is_allowed_in_development_and_tests(env):
    assert build(env, **WEAK).argon2_time_cost == 1


def test_strong_hashing_is_accepted_in_production():
    assert build("production", **STRONG).argon2_memory_cost == 65_536