from pathlib import Path

from slowapi import Limiter
from slowapi.util import get_remote_address


_SLOWAPI_CONFIG_FILE = Path(__file__).with_name("slowapi.env")


def create_limiter() -> Limiter:
    """Create a slowapi limiter without letting slowapi read project .env.

    slowapi defaults to Starlette's Config(".env") when a .env file exists in
    the current working directory. Starlette opens that file with the platform
    default encoding, which is GBK on many Windows machines and fails on UTF-8
    comments or values. Application settings are already loaded by
    app.config.Settings with env_file_encoding="utf-8", so slowapi only needs
    an empty ASCII config file here.
    """
    return Limiter(key_func=get_remote_address, config_filename=str(_SLOWAPI_CONFIG_FILE))
