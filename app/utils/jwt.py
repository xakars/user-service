from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from jwt.exceptions import ExpiredSignatureError, PyJWTError

from app.config import get_settings
from app.utils.logger import get_logger

settings = get_settings()
logger = get_logger(__name__)
ph = PasswordHasher()

SECRET_KEY = settings.JWT_SECRET_KEY
PUBLIC_KEY = settings.JWT_PUB_KEY
ALGORITHM = settings.JWT_ALGORITHM
ACCESS_TOKEN_EXPIRE_MINUTES = settings.JWT_ACCESS_TOKEN_EXPIRE_MINUTES
REFRESH_TOKEN_EXPIRE_DAYS = settings.JWT_REFRESH_TOKEN_EXPIRE_DAYS


def get_password_hash(password: str) -> str:
    return ph.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    try:
        return ph.verify(hashed_password, plain_password)
    except (VerifyMismatchError, InvalidHashError):
        return False


def create_access_token(
    data: dict[str, Any],
    expires_delta: timedelta | None = None,
) -> str:
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.now(UTC) + expires_delta
    else:
        expire = datetime.now(UTC) + timedelta(
            minutes=ACCESS_TOKEN_EXPIRE_MINUTES,
        )
    to_encode.update({
        "exp": expire,
        "iat": datetime.now(UTC),
        "type": "access",
    })
    encoded_jwt = jwt.encode(
        to_encode,
        SECRET_KEY,
        algorithm=ALGORITHM,
    )
    logger.debug(
        "Access token created",
        extra={
            "sub": data.get("sub"),
            "expires_at": expire.isoformat(),
        },
    )
    return encoded_jwt


def create_refresh_token(
    data: dict[str, Any],
    expires_delta: timedelta | None = None,
) -> str:
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.now(UTC) + expires_delta
    else:
        expire = datetime.now(UTC) + timedelta(
            days=REFRESH_TOKEN_EXPIRE_DAYS,
        )
    to_encode.update({
        "exp": expire,
        "iat": datetime.now(UTC),
        "type": "refresh",
    })
    encoded_jwt = jwt.encode(
        to_encode,
        SECRET_KEY,
        algorithm=ALGORITHM,
    )
    logger.debug(
        "Refresh token created",
        extra={
            "sub": data.get("sub"),
            "expires_at": expire.isoformat(),
        },
    )
    return encoded_jwt


def decode_token(token: str, expected_type: str = "access") -> dict[str, Any] | None:
    try:
        payload = jwt.decode(
            token,
            PUBLIC_KEY,
            algorithms=[ALGORITHM],
            options={"verify_exp": True},
        )
        token_type = payload.get("type")
        if token_type != expected_type:
            logger.warning(
                "Token type mismatch",
                extra={
                    "expected": expected_type,
                    "got": token_type,
                },
            )
            return None

        return payload

    except ExpiredSignatureError:
        logger.warning("Token expired")
        return None
    except PyJWTError as e:
        logger.error("Token decode error", error=str(e), error_type=type(e).__name__)
        return None
    except Exception as e:  # noqa: BLE001
        logger.error("Unexpected token error", error=str(e), error_type=type(e).__name__)
        return None
