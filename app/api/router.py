from fastapi import APIRouter, Depends, Query, HTTPException, Path
from sqlalchemy.orm import Session
from app.auth.dependencies import get_db, get_current_user
from app.auth.models import User
from app.schemas.book import BookCreate, BookUpdate, BookOut, PaginatedBooks
from app.services import book as book_service

router = APIRouter(prefix="/books", tags=["📚 Книги"])


@router.get(
    "/",
    response_model=PaginatedBooks,
    summary="Получить список книг",
    description="Возвращает список активных (не удалённых) книг с пагинацией. Поддерживает фильтрацию по статусу (draft/published).",
    responses={
        200: {
            "description": "Успешный ответ со списком книг и мета-информацией",
            "content": {
                "application/json": {
                    "example": {
                        "data": [
                            {
                                "id": 1,
                                "title": "Война и мир",
                                "description": "Роман-эпопея Льва Толстого",
                                "status": "published",
                                "author_name": "Лев Толстой",
                                "created_at": "2026-04-24T12:00:00Z",
                                "updated_at": None
                            },
                            {
                                "id": 2,
                                "title": "Преступление и наказание",
                                "description": "Роман Фёдора Достоевского",
                                "status": "draft",
                                "author_name": "Фёдор Достоевский",
                                "created_at": "2026-04-24T13:00:00Z",
                                "updated_at": None
                            }
                        ],
                        "meta": {
                            "total": 2,
                            "page": 1,
                            "limit": 10,
                            "total_pages": 1
                        }
                    }
                }
            }
        },
    }
)
def list_books(
    page: int = Query(
        1,
        ge=1,
        description="Номер страницы (начиная с 1)",
        examples=[1]
    ),
    limit: int = Query(
        10,
        ge=1,
        le=100,
        description="Количество книг на странице (от 1 до 100)",
        examples=[10]
    ),
    status: str = Query(
        None,
        description="Фильтр по статусу: draft (черновик) или published (опубликована). Если не указан — все активные.",
        examples=["published"]
    ),
    db: Session = Depends(get_db),
):
    books, meta = book_service.get_books(db, page=page, limit=limit, filter_status=status)
    return {"data": books, "meta": meta}


@router.get(
    "/{book_id}",
    response_model=BookOut,
    summary="Получить книгу по ID",
    description="Возвращает книгу по её уникальному идентификатору. Удалённые книги (is_deleted=true) не возвращаются.",
    responses={
        200: {
            "description": "Книга найдена",
            "content": {
                "application/json": {
                    "example": {
                        "id": 1,
                        "title": "Война и мир",
                        "description": "Роман-эпопея Льва Толстого",
                        "status": "published",
                        "author_name": "Лев Толстой",
                        "created_at": "2026-04-24T12:00:00Z",
                        "updated_at": None
                    }
                }
            }
        },
        404: {
            "description": "Книга не найдена или удалена",
            "content": {
                "application/json": {
                    "example": {"detail": "Book not found"}
                }
            }
        },
    }
)
def get_book(
    book_id: int = Path(
        ...,
        description="ID книги (целое положительное число)",
        ge=1,
        examples=[1]
    ),
    db: Session = Depends(get_db)
):
    book = book_service.get_book_by_id(db, book_id)
    if not book:
        raise HTTPException(status_code=404, detail="Book not found")
    return book


@router.post(
    "/",
    response_model=BookOut,
    status_code=201,
    summary="Создать новую книгу",
    description="Создаёт новую книгу. Статус по умолчанию — draft (черновик). Требуется авторизация (access_token в HttpOnly cookie).",
    responses={
        201: {
            "description": "Книга успешно создана",
            "content": {
                "application/json": {
                    "example": {
                        "id": 1,
                        "title": "Моя новая книга",
                        "description": "Описание книги",
                        "status": "draft",
                        "author_name": "Иван Иванов",
                        "created_at": "2026-04-24T12:00:00Z",
                        "updated_at": None
                    }
                }
            }
        },
        401: {
            "description": "Не авторизован (токен отсутствует, истёк или невалиден)",
            "content": {
                "application/json": {
                    "example": {"detail": "Not authenticated"}
                }
            }
        },
    }
)
def create_book(
    book: BookCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    Создаёт новую книгу от имени текущего авторизованного пользователя.
    """
    return book_service.create_book(db, book, current_user.id)


@router.put(
    "/{book_id}",
    response_model=BookOut,
    summary="Полное обновление книги (PUT)",
    description="Полностью заменяет все поля книги. Все поля обязательны. Требуется авторизация. Только владелец книги может её редактировать.",
    responses={
        200: {
            "description": "Книга полностью обновлена",
            "content": {
                "application/json": {
                    "example": {
                        "id": 1,
                        "title": "Новое название",
                        "description": "Новое описание",
                        "status": "published",
                        "author_name": "Автор",
                        "created_at": "2026-04-24T12:00:00Z",
                        "updated_at": "2026-04-24T13:00:00Z"
                    }
                }
            }
        },
        401: {
            "description": "Не авторизован",
            "content": {
                "application/json": {
                    "example": {"detail": "Not authenticated"}
                }
            }
        },
        403: {
            "description": "Доступ запрещён (пользователь не является владельцем книги)",
            "content": {
                "application/json": {
                    "example": {"detail": "Not your book"}
                }
            }
        },
        404: {
            "description": "Книга не найдена или удалена",
            "content": {
                "application/json": {
                    "example": {"detail": "Book not found"}
                }
            }
        },
    }
)
def full_update(
    book_id: int = Path(
        ...,
        description="ID книги для полного обновления",
        ge=1,
        examples=[1]
    ),
    book: BookCreate = ...,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    existing = book_service.get_book_by_id(db, book_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Book not found")
    if existing.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not your book")
    return book_service.update_book(db, book_id, BookUpdate(**book.model_dump()))


@router.patch(
    "/{book_id}",
    response_model=BookOut,
    summary="Частичное обновление книги (PATCH)",
    description="Обновляет только указанные поля книги. Неуказанные поля остаются без изменений. Требуется авторизация. Только владелец книги может её редактировать.",
    responses={
        200: {
            "description": "Книга частично обновлена",
            "content": {
                "application/json": {
                    "example": {
                        "id": 1,
                        "title": "Старое название (не изменилось)",
                        "description": "Старое описание (не изменилось)",
                        "status": "published",
                        "author_name": "Автор (не изменился)",
                        "created_at": "2026-04-24T12:00:00Z",
                        "updated_at": "2026-04-24T13:00:00Z"
                    }
                }
            }
        },
        401: {
            "description": "Не авторизован",
            "content": {
                "application/json": {
                    "example": {"detail": "Not authenticated"}
                }
            }
        },
        403: {
            "description": "Доступ запрещён (не владелец книги)",
            "content": {
                "application/json": {
                    "example": {"detail": "Not your book"}
                }
            }
        },
        404: {
            "description": "Книга не найдена или удалена",
            "content": {
                "application/json": {
                    "example": {"detail": "Book not found"}
                }
            }
        },
    }
)
def partial_update(
    book_id: int = Path(
        ...,
        description="ID книги для частичного обновления",
        ge=1,
        examples=[1]
    ),
    book: BookUpdate = ...,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    existing = book_service.get_book_by_id(db, book_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Book not found")
    if existing.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not your book")
    return book_service.update_book(db, book_id, book)


@router.delete(
    "/{book_id}",
    status_code=204,
    summary="Мягкое удаление книги",
    description="Помечает книгу как удалённую (is_deleted=true). Физически запись НЕ удаляется из БД. Требуется авторизация. Только владелец книги может её удалить.",
    responses={
        204: {
            "description": "Книга успешно помечена как удалённая (тело ответа пустое)"
        },
        401: {
            "description": "Не авторизован",
            "content": {
                "application/json": {
                    "example": {"detail": "Not authenticated"}
                }
            }
        },
        403: {
            "description": "Доступ запрещён (не владелец книги)",
            "content": {
                "application/json": {
                    "example": {"detail": "Not your book"}
                }
            }
        },
        404: {
            "description": "Книга не найдена или уже удалена",
            "content": {
                "application/json": {
                    "example": {"detail": "Book not found"}
                }
            }
        },
    }
)
def delete_book(
    book_id: int = Path(
        ...,
        description="ID книги для мягкого удаления",
        ge=1,
        examples=[1]
    ),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    existing = book_service.get_book_by_id(db, book_id)
    if not existing:
        raise HTTPException(status_code=404, detail="Book not found")
    if existing.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not your book")
    book_service.soft_delete_book(db, book_id)
    return None

@router.post("/{book_id}/restore", response_model=BookOut)
def restore_book(
    book_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    book = db.query(Book).filter(Book.id == book_id, Book.is_deleted == True).first()
    if not book:
        raise HTTPException(status_code=404, detail="Deleted book not found")
    if book.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Not your book")
    book.is_deleted = False
    db.commit()
    db.refresh(book)
    return book