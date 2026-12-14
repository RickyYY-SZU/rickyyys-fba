import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

import jwt

from app.core.config import settings
from app.core.errors import AppError


ITERATIONS = 600_000


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), ITERATIONS)
    return f'{salt}${digest.hex()}'


def verify_password(password: str, encoded: str) -> bool:
    salt, expected = encoded.split('$', 1)
    digest = hashlib.pbkdf2_hmac('sha256', password.encode(), bytes.fromhex(salt), ITERATIONS)
    return hmac.compare_digest(digest.hex(), expected)


DUMMY_HASH = '0' * 32 + '$' + '0' * 64


def create_token(user_id: int) -> str:
    now = datetime.now(timezone.utc)
    return jwt.encode({
        'sub': str(user_id), 'iat': now,
        'exp': now + timedelta(minutes=settings.jwt_expire_minutes),
    }, settings.jwt_secret, algorithm='HS256')


def decode_token(token: str) -> int:
    try:
        payload = jwt.decode(token, settings.jwt_secret, algorithms=['HS256'],
                             options={'require': ['sub', 'iat', 'exp']})
        user_id = int(payload['sub'])
        if user_id <= 0:
            raise ValueError('invalid subject')
        return user_id
    except (jwt.InvalidTokenError, ValueError, TypeError) as exc:
        raise AppError(401, 'Token 无效或已过期') from exc
