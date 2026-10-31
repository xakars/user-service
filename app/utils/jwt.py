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

ISSUER = "user-service"
# Один ключ подписывает токены покупателей и сотрудников. Различает их только aud:
# без него токен сотрудника прошёл бы на витрине, а токен покупателя — в админке.
AUDIENCE_STOREFRONT = "safar-storefront"
AUDIENCE_ADMIN = "safar-admin"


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
    *,
    audience: str,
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
        "iss": ISSUER,
        "aud": audience,
    })
    encoded_jwt = jwt.encode(
        to_encode,
        SECRET_KEY,
        algorithm=ALGORITHM,
    )
    logger.debug(
        "Access token created",
        sub=data.get("sub"),
        expires_at=expire.isoformat(),
    )
    return encoded_jwt


def create_refresh_token(
    data: dict[str, Any],
    expires_delta: timedelta | None = None,
    *,
    audience: str,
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
        "iss": ISSUER,
        "aud": audience,
    })
    encoded_jwt = jwt.encode(
        to_encode,
        SECRET_KEY,
        algorithm=ALGORITHM,
    )
    logger.debug(
        "Refresh token created",
        sub=data.get("sub"),
        expires_at=expire.isoformat(),
    )
    return encoded_jwt


def decode_token(token: str, expected_type: str = "access", *, audience: str) -> dict[str, Any] | None:
    try:
        payload = jwt.decode(
            token,
            PUBLIC_KEY,
            algorithms=[ALGORITHM],
            audience=audience,
            issuer=ISSUER,
            options={"verify_exp": True, "require": ["exp", "aud", "iss"]},
        )
        token_type = payload.get("type")
        if token_type != expected_type:
            logger.warning(
                "Token type mismatch",
                expected=expected_type,
                got=token_type,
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
