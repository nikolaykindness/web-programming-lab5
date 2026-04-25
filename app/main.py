import os
from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi
from app.api.router import router as books_router
from app.auth.router import router as auth_router
from app.config import DATABASE_URL

ENVIRONMENT = os.getenv("ENVIRONMENT", "development")

# Настройки Swagger
docs_url = "/docs" if ENVIRONMENT == "development" else None
redoc_url = "/redoc" if ENVIRONMENT == "development" else None

app = FastAPI(
    title="Уголок читателя API",
    description="""
## REST API для управления книгами

**Функциональность:**
- 📚 CRUD книги с мягким удалением и пагинацией
- 🔐 JWT-авторизация (access + refresh токены в HttpOnly cookies)
- 🔑 OAuth 2.0 через Яндекс ID
- 🛡️ bcrypt-хеширование паролей

**Безопасность:**
- Доступ к созданию/редактированию книг только после входа
- Токены передаются автоматически через cookies
    """,
    version="3.0.0",
    docs_url=docs_url,
    redoc_url=redoc_url,
)

app.include_router(books_router)
app.include_router(auth_router)


# Кастомная OpenAPI схема с Cookie-авторизацией
def custom_openapi():
    if app.openapi_schema:
        return app.openapi_schema
    openapi_schema = get_openapi(
        title="Уголок читателя API",
        version="3.0.0",
        routes=app.routes,
    )
    openapi_schema["components"]["securitySchemes"] = {
        "cookieAuth": {
            "type": "apiKey",
            "in": "cookie",
            "name": "access_token",
            "description": "JWT access token (устанавливается после /auth/login)"
        }
    }
    app.openapi_schema = openapi_schema
    return app.openapi_schema

app.openapi = custom_openapi

print(f"Using database: {DATABASE_URL}")
print(f"Environment: {ENVIRONMENT}")