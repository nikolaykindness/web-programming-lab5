from app.auth.services import is_access_token_valid_in_redis  # Добавь импорт
import jwt
from app.config import JWT_ACCESS_SECRET, ALGORITHM

from fastapi import Request, HTTPException, Depends
from sqlalchemy.orm import Session
from app.db.session import SessionLocal
from app.auth.services import decode_access_token, get_user_by_id
from app.auth.models import User


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    """Извлекает текущего пользователя из HttpOnly cookie с access-токеном."""
    token = request.cookies.get("access_token")
    if not token:
        raise HTTPException(status_code=401, detail="Not authenticated")

    try:
        payload = jwt.decode(token, JWT_ACCESS_SECRET, algorithms=[ALGORITHM])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="Token expired")
    except jwt.InvalidTokenError:
        raise HTTPException(status_code=401, detail="Invalid token")

    if payload.get("type") != "access":
        raise HTTPException(status_code=401, detail="Invalid token type")

    user_id = int(payload.get("sub"))
    jti = payload.get("jti")
    
    # Проверяем, не отозван ли токен в Redis
    if jti and not is_access_token_valid_in_redis(user_id, jti):
        raise HTTPException(status_code=401, detail="Token revoked (logged out)")
    
    user = get_user_by_id(db, user_id)
    if not user:
        raise HTTPException(status_code=401, detail="User not found")

    return user