import pytest
from pydantic import ValidationError

from atlas_api.config import Settings
from atlas_api.routes import Credentials, Registration
from atlas_api.security import digest, password_hasher, verify_password


def test_argon2id_hash_and_verification():
    password = "a unique long passphrase"
    encoded = password_hasher.hash(password)
    assert encoded.startswith("$argon2id$")
    assert password not in encoded
    assert verify_password(encoded, password)
    assert not verify_password(encoded, "wrong")
    assert not verify_password("broken hash", password)
    assert digest("token") != "token"


def test_normalization_and_password_policy():
    assert Credentials(email=" Person@Example.COM ", password="x").email == "person@example.com"
    for email, password in [
        ("bad", "long enough passphrase"),
        ("a@example.com", "short"),
        ("a@example.com", "a" * 20),
        ("a@example.com", "a" * 129),
    ]:
        with pytest.raises(ValidationError):
            Registration(email=email, password=password)


@pytest.mark.parametrize(
    "overrides",
    [
        {"environment": "production"},
        {"environment": "production", "cookie_secure": True},
        {"cors_origins": ["https://atlas.example/path"]},
        {"cors_origins": ["null"]},
    ],
)
def test_unsafe_settings_rejected(overrides):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, **overrides)


def test_production_requires_secure_cookie():
    settings = Settings(
        _env_file=None,
        environment="production",
        cookie_secure=True,
        cors_origins=["https://atlas.example"],
    )
    assert settings.cookie_name == "__Host-atlas_session"
