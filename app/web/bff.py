"""Thin server-side HTTP client used by the web pages.

The pages never touch CRUD or services directly: they call the same
/api endpoints the PyQt GUI uses. That keeps every access check in one
place (a storekeeper cannot do more through the browser than through the
desktop client) and means the API contract has a single implementation.

Requests go through httpx's ASGI transport, so there is no extra network
hop: the call is dispatched inside the running app.
"""
from __future__ import annotations

import re
from typing import Any, Optional

import httpx

_app = None
_client: Optional[httpx.AsyncClient] = None


def _asgi_app():
    """The FastAPI app, imported lazily.

    app.main imports the web router, so importing app.main at module level
    here would be circular. By the time the first request is served the
    module is fully loaded.
    """
    global _app
    if _app is None:
        from app.main import app as fastapi_app

        _app = fastapi_app
    return _app


def http() -> httpx.AsyncClient:
    global _client
    if _client is None:
        _client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=_asgi_app()),
            base_url="http://myequip.local",
            timeout=30.0,
        )
    return _client


def headers(token: Optional[str]) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"} if token else {}


def _json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


async def get(path: str, token: Optional[str] = None, **params) -> tuple[int, Any]:
    query = {key: value for key, value in params.items() if value not in (None, "")}
    response = await http().get(path, headers=headers(token), params=query or None)
    return response.status_code, _json(response)


async def post(path: str, token: Optional[str] = None, json: Any = None) -> tuple[int, Any]:
    response = await http().post(path, headers=headers(token), json=json)
    return response.status_code, _json(response)


async def post_files(path: str, token: Optional[str], files: dict,
                     data: Optional[dict] = None) -> tuple[int, Any]:
    """Multipart upload (photos): forwarded straight to the API."""
    response = await http().post(
        path, headers=headers(token), files=files, data=data)
    return response.status_code, _json(response)


async def get_bytes(path: str, token: Optional[str] = None) -> tuple[int, bytes, str]:
    """Fetch a binary response (an image) through the same access checks."""
    response = await http().get(path, headers=headers(token))
    content_type = response.headers.get("content-type", "application/octet-stream")
    return response.status_code, response.content, content_type


async def put(path: str, token: Optional[str] = None, json: Any = None) -> tuple[int, Any]:
    response = await http().put(path, headers=headers(token), json=json)
    return response.status_code, _json(response)


async def delete(path: str, token: Optional[str] = None) -> tuple[int, Any]:
    response = await http().delete(path, headers=headers(token))
    return response.status_code, _json(response)


# The API speaks English; the web UI speaks Russian. Only the messages a
# user can realistically see are translated, everything else falls back.
MESSAGES = {
    "Invalid invite code": "Неверный код приглашения",
    "Invite code is already used": "Этот код приглашения уже использован",
    "This account is already registered, please log in":
        "Этот аккаунт уже зарегистрирован — войдите по паролю",
    "Incorrect login or password": "Неверный телефон/почта или пароль",
    "Not authenticated": "Нужно войти в систему",
    "Access denied: user is not in your clubs": "Нет доступа к этому человеку",
    "Access denied: only the club leader can do this":
        "Это может сделать только руководитель клуба",
    "Access denied: club is not yours": "Этот клуб вам не принадлежит",
    "Only leaders can perform this action": "Это может сделать только руководитель",
    "Item is not available for issue": "Вещь недоступна для выдачи",
    "Distribution is already returned": "Эта выдача уже принята",
    "Distribution not found": "Выдача не найдена",
    "Batch must not be empty": "Партия не может быть пустой",
    "Batch must contain at least one item": "В партии должна быть хотя бы одна вещь",
    "Item model is required": "Укажите модель снаряжения",
    "Quantity must be at least 1": "Количество должно быть положительным",
    "No distributions selected": "Не выбрано ни одной выдачи",
    "The getter is not a member of this club": "Получатель не состоит в клубе вещи",
    "The giver must be a leader or storekeeper of this club":
        "Выдающий должен быть руководителем или завхозом клуба",
    "The accepter must be a leader or storekeeper of this club":
        "Принимающий должен быть руководителем или завхозом клуба",
    "Source and destination storages must differ":
        "Склад назначения совпадает с текущим складом вещи",
    "Source storage not found": "Текущий склад вещи не найден",
    "Destination storage not found": "Склад назначения не найден",
    "Item is currently issued to a person and cannot be transferred":
        "Вещь выдана — сначала примите её возврат",
    "Item is lost and cannot be transferred": "Вещь числится потерянной",
    "Source storage belongs to another club": "Текущий склад принадлежит другому клубу",
    "Destination storage belongs to another club":
        "Склад назначения принадлежит другому клубу",
    "The mover must be a leader or storekeeper of this club":
        "Перемещающий должен быть руководителем или завхозом клуба",
    "The receiver must be a leader or storekeeper of this club":
        "Принимающий должен быть руководителем или завхозом клуба",
    "Breakdown is already repaired": "Эта поломка уже отмечена как отремонтированная",
    "Breakdown not found": "Поломка не найдена",
    "Item not found": "Вещь не найдена",
    "Storage not found": "Склад не найден",
    "This phone number is already registered": "Этот телефон уже зарегистрирован",
    "Email already registered": "Эта почта уже зарегистрирована",
    "User not found": "Человек не найден",
    "Club already exists": "Клуб с таким названием уже есть",
    "Club not found": "Клуб не найден",
    "Member not found": "Участник не найден",
    "The club leader cannot be removed from the club":
        "Руководителя нельзя убрать из клуба",
    "This club already has a leader": "В клубе уже есть руководитель",
    "A storekeeper invite needs club_id": "Для инвайта завхоза нужен клуб",
    "A leader invite must not have club_id": "Инвайт руководителя не привязан к клубу",
    "Role must be 'storekeeper' or 'tourist'": "Роль должна быть «завхоз» или «турист»",
    "Photo not found": "Фото не найдено",
    "Photo file not found": "Файл фото не найден",
    "The standard photo belongs to another club":
        "Стандартное фото принадлежит другому клубу",
    "The photo belongs to another club": "Фото принадлежит другому клубу",
    "This photo is already on the item": "Это фото уже добавлено к вещи",
    "Category not found": "Категория не найдена",
    "Parent category not found": "Родительская категория не найдена",
    "A category cannot be its own parent":
        "Категория не может быть родителем самой себе",
    "The file is empty": "Файл пуст",
    "Photo is too large": "Фото слишком большое",
    "Only JPEG, PNG and WebP images are supported":
        "Поддерживаются только изображения JPEG, PNG и WebP",
    "Too many photos for this item": "У вещи слишком много фотографий",
    "Item has history and cannot be deleted":
        "У вещи есть история (выдачи, перемещения или поломки) — удаление "
        "запрещено. Отметьте её как «Потеряно» через «Изменить».",
    "Parameter is used by items and cannot be deleted":
        "Свойство используется у вещей — удаление запрещено",
    "Parameter is still attached to categories":
        "Свойство привязано к категориям — сначала отвяжите его",
    "Parameter not found": "Свойство не найдено",
    "No items selected": "Не отмечено ни одной единицы",
    "Items must belong to the same club":
        "Выбранные вещи принадлежат разным клубам",
    "Too many items in one issue (max 100)":
        "Слишком много единиц в одной выдаче (максимум 100)",
    "Password must be at least 8 characters":
        "Пароль должен быть не короче 8 символов",
    "Password must be at most 72 bytes":
        "Пароль слишком длинный: не больше 72 байт",
    "Current password is incorrect": "Текущий пароль введён неверно",
    "Only a storekeeper of your club can get a new password":
        "Пароль можно сбросить только завхозу вашего клуба",
    "A storekeeper can only be added by invite":
        "Завхоза можно добавить только по инвайту для завхоза",
    "Person already works in this club": "Этот человек уже работает в клубе",
    "Session expired, please log in again": "Сессия истекла, войдите снова",
    "This person belongs to another club: use the invite of that club":
        "Эта запись относится к другому клубу: нужен инвайт для завхоза именно этого клуба",
}


def error_detail(payload: Any, fallback: str = "Не удалось выполнить операцию") -> str:
    """Extract a readable message from an API error payload."""
    if isinstance(payload, dict):
        detail = payload.get("detail")
        if isinstance(detail, str):
            if detail.startswith("Not enough available units for model "):
                match = re.match(
                    r"Not enough available units for model '(.+)' "
                    r"\(requested (\d+), available (\d+)\)",
                    detail,
                )
                if match:
                    return (
                        f"Недостаточно свободных единиц модели «{match.group(1)}»: "
                        f"нужно {match.group(2)}, доступно {match.group(3)}"
                    )
            if detail.startswith("Not enough units for model "):
                match = re.match(
                    r"Not enough units for model '(.+)' in the source storage "
                    r"\(requested (\d+), available (\d+)\)",
                    detail,
                )
                if match:
                    return (
                        f"На складе-источнике недостаточно единиц модели "
                        f"«{match.group(1)}»: нужно {match.group(2)}, "
                        f"доступно {match.group(3)}"
                    )
            if detail.startswith("Too many items in one batch"):
                return "Слишком много единиц в одной партии (максимум 100)"
            if detail.startswith("Item '") and " is not available for issue" in detail:
                match = re.match(
                    r"Item '(.+)' is not available for issue \(current status: (.+)\)",
                    detail,
                )
                if match:
                    return (
                        f"Вещь «{match.group(1)}» уже недоступна для выдачи "
                        f"(статус: {match.group(2)}). Обновите список."
                    )
            return MESSAGES.get(detail, detail)
        if isinstance(detail, list) and detail:
            first = detail[0]
            if isinstance(first, dict):
                return str(first.get("msg") or fallback)
    return fallback
