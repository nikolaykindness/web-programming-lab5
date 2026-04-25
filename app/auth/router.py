import secrets
import jwt
from app.config import JWT_ACCESS_SECRET, ALGORITHM
from fastapi import APIRouter, Depends, HTTPException, Response, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.config import YANDEX_CLIENT_ID, YANDEX_CLIENT_SECRET, YANDEX_REDIRECT_URI
from app.auth.schemas import UserRegister, UserLogin, UserOut, MessageResponse
from app.auth.services import (
    register_user,
    authenticate_user,
    create_access_token,
    create_refresh_token,
    save_refresh_token,
    decode_refresh_token,
    revoke_refresh_token,
    revoke_all_user_tokens,
    hash_token,
    get_yandex_user_info,
    find_or_create_yandex_user,
    save_access_token_to_redis,
    revoke_access_token_in_redis,
    revoke_all_access_tokens_in_redis,
)
from app.cache.redis_client import redis_client
from app.auth.dependencies import get_db, get_current_user
from app.auth.models import User, RefreshToken

router = APIRouter(prefix="/auth", tags=["🔐 Авторизация"])


def set_auth_cookies(response: Response, access_token: str, refresh_token: str):
    """Устанавливает access и refresh токены в HttpOnly cookies."""
    response.set_cookie(
        key="access_token",
        value=access_token,
        httponly=True,
        samesite="lax",
        max_age=15 * 60,
        path="/",
        secure=False,
    )
    response.set_cookie(
        key="refresh_token",
        value=refresh_token,
        httponly=True,
        samesite="lax",
        max_age=7 * 24 * 60 * 60,
        path="/",
        secure=False,
    )


def clear_auth_cookies(response: Response):
    """Удаляет cookies с токенами."""
    response.delete_cookie(key="access_token", path="/")
    response.delete_cookie(key="refresh_token", path="/")


@router.post(
    "/register",
    response_model=UserOut,
    status_code=201,
    summary="Регистрация нового пользователя",
    description="Создаёт нового пользователя с email и паролем. Пароль хешируется через bcrypt с автоматической солью.",
    responses={
        201: {"description": "Пользователь успешно создан"},
        409: {"description": "Пользователь с таким email уже существует"},
    },
    tags=["🔐 Авторизация"]
)
def register(user_data: UserRegister, db: Session = Depends(get_db)):
    try:
        user = register_user(db, user_data)
        return user
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))


@router.post(
    "/login",
    response_model=UserOut,
    summary="Вход в систему",
    description="Аутентифицирует пользователя по email и паролю. При успехе устанавливает JWT-токены в HttpOnly cookies.",
    responses={
        200: {"description": "Успешный вход, cookies установлены"},
        401: {"description": "Неверный email или пароль"},
    },
    tags=["🔐 Авторизация"]
)
def login(
    response: Response,
    user_data: UserLogin,
    db: Session = Depends(get_db),
):
    user = authenticate_user(db, user_data.email, user_data.password)
    if not user:
        raise HTTPException(status_code=401, detail="Invalid email or password")

    access_token, access_jti = create_access_token(user.id)
    save_access_token_to_redis(user.id, access_jti)
    refresh_token = create_refresh_token(user.id)
    save_refresh_token(db, user.id, refresh_token)
    set_auth_cookies(response, access_token, refresh_token)

    return user


@router.post(
    "/refresh",
    response_model=MessageResponse,
    summary="Обновить пару токенов",
    description="Обменивает действующий refresh-токен на новую пару токенов. Старый refresh-токен отзывается.",
    responses={
        200: {"description": "Токены успешно обновлены"},
        401: {"description": "Refresh-токен отсутствует, истёк или отозван"},
    },
    tags=["🔐 Авторизация"]
)
def refresh_tokens(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
):
    old_refresh_token = request.cookies.get("refresh_token")
    if not old_refresh_token:
        raise HTTPException(status_code=401, detail="Refresh token missing")

    payload = decode_refresh_token(old_refresh_token)
    if not payload:
        raise HTTPException(status_code=401, detail="Invalid or expired refresh token")

    user_id = int(payload.get("sub"))
    token_hash = hash_token(old_refresh_token)

    db_token = db.query(RefreshToken).filter(
        RefreshToken.token_hash == token_hash,
        RefreshToken.is_revoked == False,
    ).first()

    if not db_token:
        raise HTTPException(status_code=401, detail="Refresh token revoked or not found")

    revoke_refresh_token(db, token_hash)

    new_access_token, new_access_jti = create_access_token(user_id)
    save_access_token_to_redis(user_id, new_access_jti)
    new_refresh_token = create_refresh_token(user_id)
    save_refresh_token(db, user_id, new_refresh_token)
    set_auth_cookies(response, new_access_token, new_refresh_token)

    return {"message": "Tokens refreshed"}


@router.get(
    "/whoami",
    response_model=UserOut,
    summary="Проверить статус авторизации",
    description="Возвращает данные текущего авторизованного пользователя. Результат кешируется в Redis на 5 минут.",
    responses={
        200: {"description": "Пользователь авторизован"},
        401: {"description": "Не авторизован"},
    },
    tags=["🔐 Авторизация"]
)
def whoami(current_user: User = Depends(get_current_user)):
    # Пробуем получить из кеша
    cache_key = f"wp:users:profile:{current_user.id}"
    cached = redis_client.get(cache_key)
    if cached:
        return UserOut(**cached)

    # Кеша нет — возвращаем из БД и сохраняем в кеш
    user_data = {
        "id": current_user.id,
        "email": current_user.email,
        "display_name": current_user.display_name,
        "is_active": current_user.is_active,
        "created_at": current_user.created_at.isoformat() if current_user.created_at else None,
    }
    redis_client.set(cache_key, user_data, ttl=300)

    return current_user


@router.post(
    "/logout",
    response_model=MessageResponse,
    summary="Выход (текущая сессия)",
    description="Отзывает текущий refresh-токен и access-токен, удаляет cookies. Текущая сессия завершается.",
    responses={
        200: {"description": "Успешный выход"},
    },
    tags=["🔐 Авторизация"]
)
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    # Отзываем refresh-токен
    refresh_token = request.cookies.get("refresh_token")
    if refresh_token:
        token_hash = hash_token(refresh_token)
        revoke_refresh_token(db, token_hash)

    # Отзываем access-токен (мгновенный logout через Redis)
    user_id = None
    access_token = request.cookies.get("access_token")
    if access_token:
        try:
            payload = jwt.decode(access_token, JWT_ACCESS_SECRET, algorithms=[ALGORITHM])
            jti = payload.get("jti")
            user_id = int(payload.get("sub"))
            if jti:
                revoke_access_token_in_redis(user_id, jti)
        except Exception:
            pass

    # Инвалидируем кеш профиля
    if user_id:
        redis_client.delete(f"wp:users:profile:{user_id}")

    clear_auth_cookies(response)
    return {"message": "Logged out"}


@router.post(
    "/logout-all",
    response_model=MessageResponse,
    summary="Выход со всех устройств",
    description="Отзывает ВСЕ refresh-токены и access-токены текущего пользователя. Завершает все сессии.",
    responses={
        200: {"description": "Успешный выход со всех устройств"},
        401: {"description": "Не авторизован"},
    },
    tags=["🔐 Авторизация"]
)
def logout_all(response: Response, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    revoke_all_user_tokens(db, current_user.id)
    revoke_all_access_tokens_in_redis(current_user.id)

    # Инвалидируем кеш профиля
    redis_client.delete(f"wp:users:profile:{current_user.id}")

    clear_auth_cookies(response)
    return {"message": "Logged out from all devices"}


# ========== OAuth 2.0 (Яндекс) ==========

@router.get(
    "/oauth/yandex",
    summary="Вход через Яндекс ID",
    description="Перенаправляет пользователя на страницу авторизации Яндекса.",
    responses={
        302: {"description": "Перенаправление на страницу авторизации Яндекса"},
    },
    tags=["🔑 OAuth 2.0"]
)
async def oauth_yandex():
    state = secrets.token_urlsafe(32)
    yandex_auth_url = (
        f"https://oauth.yandex.ru/authorize"
        f"?response_type=code"
        f"&client_id={YANDEX_CLIENT_ID}"
        f"&redirect_uri={YANDEX_REDIRECT_URI}"
        f"&state={state}"
    )
    return RedirectResponse(url=yandex_auth_url)


@router.get(
    "/oauth/yandex/callback",
    summary="Callback Яндекс ID",
    description="Обрабатывает ответ от Яндекса после авторизации пользователя.",
    responses={
        200: {"description": "OAuth вход успешен"},
        400: {"description": "Не удалось получить данные пользователя от Яндекса"},
    },
    tags=["🔑 OAuth 2.0"]
)
async def oauth_yandex_callback(
    code: str,
    state: str,
    response: Response,
    db: Session = Depends(get_db),
):
    user_info = await get_yandex_user_info(code)

    if not user_info:
        raise HTTPException(status_code=400, detail="Failed to get user info from Yandex")

    yandex_id = user_info.get("id")
    email = user_info.get("default_email", f"{yandex_id}@yandex.ru")
    display_name = user_info.get("display_name", user_info.get("real_name", "Yandex User"))

    user = find_or_create_yandex_user(db, str(yandex_id), email, display_name)

    access_token, access_jti = create_access_token(user.id)
    save_access_token_to_redis(user.id, access_jti)
    refresh_token = create_refresh_token(user.id)
    save_refresh_token(db, user.id, refresh_token)
    set_auth_cookies(response, access_token, refresh_token)

    return {"message": "OAuth login successful", "user_id": user.id}