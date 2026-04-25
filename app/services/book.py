from sqlalchemy.orm import Session
from app.models.book import Book
from app.schemas.book import BookCreate, BookUpdate, BookOut
from app.cache.redis_client import redis_client


def _invalidate_book_cache():
    """
    Инвалидирует все ключи кеша, связанные со списками книг.
    Вызывается при создании, обновлении и удалении книги.
    """
    redis_client.delete_by_pattern("wp:books:list:*")


def get_books(db: Session, page: int = 1, limit: int = 10, filter_status: str = None):
    """
    Получает список книг с пагинацией.
    Сначала проверяет кеш Redis.
    Если в кеше нет — запрашивает БД, сохраняет в кеш и возвращает.
    """
    # Формируем уникальный ключ кеша с учётом параметров
    cache_key = f"wp:books:list:page:{page}:limit:{limit}"
    if filter_status:
        cache_key += f":status:{filter_status}"
    
    # Проверяем кеш
    cached = redis_client.get(cache_key)
    if cached:
        # Кеш найден (Cache Hit) — возвращаем данные без запроса к БД
        books = [BookOut(**item) for item in cached["data"]]
        return books, cached["meta"]
    
    # Кеша нет (Cache Miss) — запрашиваем БД
    query = db.query(Book).filter(Book.is_deleted == False)
    if filter_status:
        query = query.filter(Book.status == filter_status)
    
    total = query.count()
    total_pages = (total + limit - 1) // limit if total > 0 else 0
    offset = (page - 1) * limit
    books = query.order_by(Book.id).offset(offset).limit(limit).all()
    
    meta = {"total": total, "page": page, "limit": limit, "total_pages": total_pages}
    
    # Сериализуем книги в словари для сохранения в кеш
    books_data = [
        {
            "id": b.id,
            "title": b.title,
            "description": b.description,
            "status": b.status,
            "author_name": b.author_name,
            "created_at": b.created_at.isoformat() if b.created_at else None,
            "updated_at": b.updated_at.isoformat() if b.updated_at else None,
        }
        for b in books
    ]
    
    # Сохраняем в кеш с TTL
    redis_client.set(cache_key, {"data": books_data, "meta": meta})
    
    return books, meta


def get_book_by_id(db: Session, book_id: int):
    """Получает книгу по ID (без кеширования — детальные данные редко запрашиваются)."""
    book = db.query(Book).filter(Book.id == book_id, Book.is_deleted == False).first()
    return book


def create_book(db: Session, book_data: BookCreate, user_id: int):
    """Создаёт книгу и инвалидирует кеш списков."""
    book = Book(**book_data.model_dump(), user_id=user_id)
    db.add(book)
    db.commit()
    db.refresh(book)
    # Инвалидируем кеш списков (новая книга меняет порядок/количество)
    _invalidate_book_cache()
    return book


def update_book(db: Session, book_id: int, book_data: BookUpdate):
    """Обновляет книгу и инвалидирует кеш списков и кеш конкретной книги."""
    book = get_book_by_id(db, book_id)
    if not book:
        return None
    update_dict = book_data.model_dump(exclude_unset=True)
    for field, value in update_dict.items():
        setattr(book, field, value)
    db.commit()
    db.refresh(book)
    # Инвалидируем кеш списков и кеш конкретной книги
    _invalidate_book_cache()
    redis_client.delete(f"wp:books:detail:{book_id}")
    return book


def soft_delete_book(db: Session, book_id: int):
    """Мягко удаляет книгу и инвалидирует кеш."""
    book = get_book_by_id(db, book_id)
    if not book:
        return None
    book.is_deleted = True
    db.commit()
    # Инвалидируем кеш
    _invalidate_book_cache()
    redis_client.delete(f"wp:books:detail:{book_id}")
    return True