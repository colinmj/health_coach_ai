import os

from cryptography.fernet import Fernet

_TOKEN_KEY = "TOKEN_ENCRYPTION_KEY"


def _get_fernet(key_env: str = "BLOODWORK_ENCRYPTION_KEY") -> Fernet:
    key = os.environ[key_env]
    return Fernet(key.encode() if isinstance(key, str) else key)


def encrypt(value: str | float | int | None, key_env: str = "BLOODWORK_ENCRYPTION_KEY") -> str | None:
    if value is None:
        return None
    return _get_fernet(key_env).encrypt(str(value).encode()).decode()


def decrypt(token: str | None, key_env: str = "BLOODWORK_ENCRYPTION_KEY") -> str | None:
    if token is None:
        return None
    return _get_fernet(key_env).decrypt(token.encode()).decode()


def encrypt_token(value: str | None) -> str | None:
    return encrypt(value, _TOKEN_KEY)


def decrypt_token(token: str | None) -> str | None:
    return decrypt(token, _TOKEN_KEY)
