from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple

import bcrypt
import jwt
from sqlalchemy.orm import Session
import httpx
import uuid 
from app.cache.redis_client import redis_client
from app.config import YANDEX_CLIENT_ID, YANDEX_CLIENT_SECRET, YANDEX_REDIRECT_URI

from app.config import (
    JWT_ACCESS_SECRET,
    JWT_REFRESH_SECRET,
    JWT_ACCESS_EXPIRATION_MINUTES,
    JWT_REFRESH_EXPIRATION_DAYS,
    ALGORITHM,
)
from app.auth.models import User, RefreshToken
from app.auth.schemas import UserRegister


def hash_password(password: str) -> str:
    """Хеширует пароль с автоматической солью (bcrypt)."""
    salt = bcrypt.gensalt()
    hashed = bcrypt.hashpw(password.encode("utf-8"), salt)
    return hashed.decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Проверяет, соответствует ли пароль хешу."""
    return bcrypt.checkpw(
        plain_password.encode("utf-8"),
        hashed_password.encode("utf-8"),
    )


def create_access_token(user_id: int) -> tuple[str, str]:
    """
    Создаёт JWT access token с уникальным идентификатором (JTI).
    Возвращает кортеж: (token, jti).
    
    JTI нужен для хранения в Redis и возможности мгновенного отзыва токена.
    """
    jti = str(uuid.uuid4())  # Уникальный идентификатор токена
    expire = datetime.now(timezone.utc) + timedelta(minutes=JWT_ACCESS_EXPIRATION_MINUTES)
    payload = {
        "sub": str(user_id),
        "type": "access",
        "jti": jti,  # <-- добавляем JTI
        "exp": expire,
        "iat": datetime.now(timezone.utc),
    }
    token = jwt.encode(payload, JWT_ACCESS_SECRET, algorithm=ALGORITHM)
    return token, jti


def create_refresh_token(user_id: int) -> str:
    """Создаёт JWT refresh token."""
    expire = datetime.now(timezone.utc) + timedelta(days=JWT_REFRESH_EXPIRATION_DAYS)
    payload = {
        "sub": str(user_id),
        "type": "refresh",
        "exp": expire,
        "iat": datetime.now(timezone.utc),
    }
    return jwt.encode(payload, JWT_REFRESH_SECRET, algorithm=ALGORITHM)


def decode_access_token(token: str) -> Optional[dict]:
    """Декодирует и проверяет access token. Возвращает payload или None."""
    try:
        payload = jwt.decode(token, JWT_ACCESS_SECRET, algorithms=[ALGORITHM])
        if payload.get("type") != "access":
            return None
        return payload
    except jwt.ExpiredSignatureError:
        return None
    except jwt.InvalidTokenError:
        return None


def decode_refresh_token(token: str) -> Optional[dict]:
    """Декодирует и проверяет refresh token. Возвращает payload или None."""
    try:
        payload = jwt.decode(token, JWT_REFRESH_SECRET, algorithms=[ALGORITHM])
        if payload.get("type") != "refresh":
            return None
        return payload
    except jwt.ExpiredSignatureError:
        return None
    except jwt.InvalidTokenError:
        return None


def hash_token(token: str) -> str:
    """Хеширует токен для хранения в БД."""
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(token.encode("utf-8"), salt).decode("utf-8")


def verify_token_hash(token: str, hashed: str) -> bool:
    """Проверяет, соответствует ли токен его хешу в БД."""
    return bcrypt.checkpw(token.encode("utf-8"), hashed.encode("utf-8"))


def register_user(db: Session, user_data: UserRegister) -> User:
    """Регистрирует нового пользователя."""
    # Проверка, существует ли уже такой email
    existing = db.query(User).filter(User.email == user_data.email, User.is_deleted == False).first()
    if existing:
        raise ValueError("User with this email already exists")

    user = User(
        email=user_data.email,
        hashed_password=hash_password(user_data.password),
        display_name=user_data.display_name,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def authenticate_user(db: Session, email: str, password: str) -> Optional[User]:
    """Проверяет учётные данные пользователя."""
    user = db.query(User).filter(User.email == email, User.is_deleted == False).first()
    if not user:
        return None
    if not verify_password(password, user.hashed_password):
        return None
    return user


def save_refresh_token(db: Session, user_id: int, token: str) -> RefreshToken:
    """Сохраняет хеш refresh-токена в БД."""
    expires_at = datetime.now(timezone.utc) + timedelta(days=JWT_REFRESH_EXPIRATION_DAYS)
    refresh_token = RefreshToken(
        user_id=user_id,
        token_hash=hash_token(token),
        expires_at=expires_at,
    )
    db.add(refresh_token)
    db.commit()
    db.refresh(refresh_token)
    return refresh_token


def revoke_refresh_token(db: Session, token_hash: str) -> bool:
    """Отзывает refresh-токен (делает его недействительным)."""
    token = db.query(RefreshToken).filter(
        RefreshToken.token_hash == token_hash,
        RefreshToken.is_revoked == False,
    ).first()
    if token:
        token.is_revoked = True
        db.commit()
        return True
    return False


def revoke_all_user_tokens(db: Session, user_id: int) -> None:
    """Отзывает все refresh-токены пользователя (выход со всех устройств)."""
    db.query(RefreshToken).filter(
        RefreshToken.user_id == user_id,
        RefreshToken.is_revoked == False,
    ).update({"is_revoked": True})
    db.commit()

def get_user_by_id(db: Session, user_id: int) -> Optional[User]:
    """Получает активного пользователя по ID."""
    return db.query(User).filter(User.id == user_id, User.is_deleted == False).first()

async def get_yandex_user_info(code: str) -> Optional[dict]:
    """Обменивает код авторизации на токен и получает данные пользователя Яндекса."""
    async with httpx.AsyncClient() as client:
        token_response = await client.post(
            "https://oauth.yandex.ru/token",
            data={
                "grant_type": "authorization_code",
                "code": code,
                "client_id": YANDEX_CLIENT_ID,
                "client_secret": YANDEX_CLIENT_SECRET,
                "redirect_uri": YANDEX_REDIRECT_URI,
            },
        )
        
        if token_response.status_code != 200:
            return None
        
        token_data = token_response.json()
        access_token = token_data.get("access_token")
        
        if not access_token:
            return None
        
        user_response = await client.get(
            "https://login.yandex.ru/info",
            headers={"Authorization": f"OAuth {access_token}"},
        )
        
        if user_response.status_code != 200:
            return None
        
        return user_response.json()


def find_or_create_yandex_user(db: Session, yandex_id: str, email: str, display_name: str) -> User:
    """Находит пользователя по yandex_id или создаёт нового."""
    user = db.query(User).filter(User.yandex_id == yandex_id).first()
    
    if not user:
        user = User(
            yandex_id=yandex_id,
            email=email,
            display_name=display_name,
            hashed_password="",
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    
    return user

def save_access_token_to_redis(user_id: int, jti: str, ttl_minutes: int = None):
    """
    Сохраняет JTI access-токена в Redis.
    Ключ: wp:auth:user:{user_id}:access:{jti}
    Значение: "valid"
    TTL: равен времени жизни access-токена (по умолчанию 15 минут)
    
    Это нужно для проверки при каждом запросе — если ключа нет в Redis,
    значит токен был отозван (logout) и доступ должен быть запрещён.
    """
    if ttl_minutes is None:
        ttl_minutes = JWT_ACCESS_EXPIRATION_MINUTES
    
    key = f"wp:auth:user:{user_id}:access:{jti}"
    ttl_seconds = ttl_minutes * 60
    redis_client.set(key, {"status": "valid", "user_id": user_id}, ttl_seconds)


def is_access_token_valid_in_redis(user_id: int, jti: str) -> bool:
    """
    Проверяет, существует ли JTI access-токена в Redis.
    Возвращает True, если токен валиден (есть в Redis).
    Возвращает False, если токен отозван (удалён из Redis при logout).
    
    Если Redis недоступен — возвращает True (не блокируем работу приложения).
    """
    if not redis_client.available:
        return True  # Если Redis упал — пропускаем проверку
    
    key = f"wp:auth:user:{user_id}:access:{jti}"
    return redis_client.exists(key)


def revoke_access_token_in_redis(user_id: int, jti: str):
    """
    Отзывает access-токен: удаляет его JTI из Redis.
    Вызывается при logout.
    """
    key = f"wp:auth:user:{user_id}:access:{jti}"
    redis_client.delete(key)


def revoke_all_access_tokens_in_redis(user_id: int):
    """
    Отзывает все access-токены пользователя.
    Вызывается при logout-all.
    """
    pattern = f"wp:auth:user:{user_id}:access:*"
    redis_client.delete_by_pattern(pattern)