"""Shared pieces for the web pages: templates, rendering, small helpers."""
from __future__ import annotations

from datetime import date, datetime
from pathlib import Path
from typing import Optional
from urllib.parse import urlencode

from fastapi import Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from app import labels
from app.logging_config import client_ip, security_logger
from app.models.distribution_model import ACTIVE_DISTRIBUTION_STATUSES
from app.web import auth, bff

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
templates.env.globals.update(
    translate_status=labels.translate_status,
    translate_role=labels.translate_role,
    staff_roles=labels.STAFF_ROLES,
    overdue_label=labels.OVERDUE_LABEL,
)


def ru_date(value) -> str:
    """ISO date from the API -> dd.mm.yyyy (empty values become a dash)."""
    if not value:
        return "—"
    try:
        return date.fromisoformat(str(value)[:10]).strftime("%d.%m.%Y")
    except ValueError:
        return str(value)


def ru_datetime(value) -> str:
    """ISO timestamp from the API -> dd.mm.yyyy HH:MM."""
    if not value:
        return "—"
    try:
        return datetime.fromisoformat(
            str(value).replace("Z", "+00:00")).strftime("%d.%m.%Y %H:%M")
    except ValueError:
        return str(value)


templates.env.globals.update(ru_date=ru_date, ru_datetime=ru_datetime)

FLASH_MESSAGES = {
    "issued": "Снаряжение выдано",
    "accepted": "Снаряжение принято",
    "accepted_batch": "Отмеченные выдачи приняты",
    "registered": "Регистрация завершена — войдите с новым паролем",
    "logged_out": "Вы вышли из системы",
    "transferred": "Снаряжение перемещено",
    "breakdown_reported": "Поломка зарегистрирована",
    "breakdown_repaired": "Поломка отмечена как отремонтированная",
    "person_created": "Человек добавлен в клуб",
    "person_updated": "Данные человека сохранены",
    "person_deleted": "Человек удалён",
    "club_created": "Клуб создан",
    "club_updated": "Название клуба изменено",
    "member_added": "Роль в клубе сохранена",
    "member_removed": "Человек убран из клуба",
    "invite_created": "Код приглашения создан",
    "storage_created": "Склад добавлен",
    "storage_updated": "Склад сохранён",
    "storage_deleted": "Склад удалён",
    "category_created": "Категория добавлена",
    "category_updated": "Категория сохранена",
    "category_photo_saved": "Стандартное фото категории сохранено",
    "parameter_attached": "Свойство добавлено к категории",
    "parameter_detached": "Свойство отвязано от категории",
    "parameter_updated": "Свойство сохранено",
    "property_deleted": "Свойство удалено",
    "item_created": "Снаряжение добавлено",
    "items_created": "Партия снаряжения добавлена",
    "item_updated": "Снаряжение сохранено",
    "item_deleted": "Снаряжение удалено",
    "item_duplicated": "Создана копия снаряжения",
    "items_duplicated": "Созданы копии снаряжения",
    "photo_added": "Фотография добавлена",
    "photo_attached": "Фотография добавлена из библиотеки",
    "photo_deleted": "Фотография удалена",
    "password_set": "Пароль задан. Передайте его человеку лично.",
    "password_changed": "Пароль изменён",
}

ITEM_STATUSES = labels.ITEM_STATUSES

USER_STATUSES = labels.USER_STATUSES

PARAM_TYPES = (("int", "Число"), ("float", "Число дробное"), ("str", "Текст"), ("bool", "Да/Нет"))
PARAM_TYPE_LABELS = dict(PARAM_TYPES)


def render(request: Request, name: str, user: Optional[dict] = None,
           status_code: int = 200, **context) -> HTMLResponse:
    context.setdefault("error", request.query_params.get("error"))
    context.setdefault("ok", FLASH_MESSAGES.get(request.query_params.get("ok", "")))
    context["request"] = request
    context["user"] = user
    context["csrf_token"] = auth.csrf_value(request)
    context["is_leader"] = bool(user) and user.get("role") == "leader"
    context["staff"] = bool(user) and is_staff(user)
    context["led_clubs"] = led_clubs(user)
    return templates.TemplateResponse(request, name, context, status_code=status_code)


def fragment(request: Request, name: str, **context) -> HTMLResponse:
    """HTMX partial: only the fragment body, no layout."""
    context["request"] = request
    return templates.TemplateResponse(request, name, context)


def safe_next(target: Optional[str]) -> str:
    """Only same-site relative redirects are allowed after login."""
    if not target or not target.startswith("/") or target.startswith("//"):
        return "/app/items"
    return target


def form_int(value: Optional[str]) -> Optional[int]:
    """An optional integer form field: "" means "not chosen".

    A browser always submits a <select>, so its empty "Нет" option
    arrives as an empty string. Declaring the field as Optional[int]
    would make FastAPI reject the whole form with 422 before the route
    runs, so optional selects are read as text and parsed here.
    """
    text = (value or "").strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def query_int(value: Optional[str]) -> Optional[int]:
    """An optional integer query parameter: "" means "not chosen".

    Filter forms submit every <select>, including the empty "Все"
    option. A URL such as /app/items?club_id=&storage_id=1 must be
    understood instead of rejected by FastAPI with 422, so optional
    integer query fields are read as text and parsed here.
    """
    return form_int(value)


def with_query(path: str, **params) -> str:
    query = urlencode({key: value for key, value in params.items() if value not in (None, "")})
    return f"{path}?{query}" if query else path


def redirect(path: str, **params):
    from fastapi.responses import RedirectResponse

    return RedirectResponse(with_query(path, **params), status_code=303)


def is_staff(user: dict) -> bool:
    """Leader or storekeeper of at least one club."""
    if user.get("role") in labels.STAFF_ROLES:
        return True
    return any(
        membership.get("role") in labels.STAFF_ROLES
        for membership in user.get("memberships") or []
    )


def is_leader(user: dict) -> bool:
    return user.get("role") == "leader"


def led_clubs(user: Optional[dict]) -> list:
    """Clubs the user leads (the only ones where the leader-only API works)."""
    if not user:
        return []
    return [
        membership.get("club_id")
        for membership in user.get("memberships") or []
        if membership.get("role") == "leader"
    ]


def fio(user: Optional[dict]) -> str:
    if not user:
        return ""
    parts = [user.get("surname", ""), user.get("name", ""), user.get("last_name") or ""]
    return " ".join(part for part in parts if part).strip()


def club_members(users: list, club_id: Optional[int]) -> list:
    """People who belong to the club (any role)."""
    if club_id is None:
        return []
    result = []
    for user in users:
        for membership in user.get("memberships") or []:
            if membership.get("club_id") == club_id:
                result.append(user)
                break
    return result


def club_staff(users: list, club_id: Optional[int]) -> list:
    """People with a staff role in the club."""
    return [
        user for user in club_members(users, club_id)
        if any(
            membership.get("club_id") == club_id
            and membership.get("role") in labels.STAFF_ROLES
            for membership in user.get("memberships") or []
        )
    ]


def club_storages(storages: list, club_id: Optional[int]) -> list:
    return [storage for storage in storages if storage.get("club_id") == club_id]


def parse_date(value: Optional[str], fallback: date) -> str:
    try:
        return date.fromisoformat((value or "").strip()).isoformat()
    except ValueError:
        return fallback.isoformat()


# ---------- overdue issues ----------
def overdue_days(record: Optional[dict], today: Optional[date] = None) -> int:
    """How many days an active issue is past its return date.

    The value is derived on every render: overdue is a function of today's
    date, so storing it would go stale without a nightly job. A record
    without an expiration date is never overdue.
    """
    if not record or record.get("status") not in ACTIVE_DISTRIBUTION_STATUSES:
        return 0
    value = record.get("expiration_date")
    if not value:
        return 0
    try:
        due = date.fromisoformat(str(value)[:10])
    except ValueError:
        return 0
    return max(0, ((today or date.today()) - due).days)


def active_by_item(records: list) -> dict:
    """Latest active issue per item id (an item has at most one)."""
    result: dict[int, dict] = {}
    for record in records or []:
        if record.get("status") not in ACTIVE_DISTRIBUTION_STATUSES:
            continue
        item_id = record.get("item_id")
        if item_id is None:
            continue
        current = result.get(item_id)
        if current is None or record.get("id", 0) > current.get("id", 0):
            result[item_id] = record
    return result


templates.env.globals.update(overdue_days=overdue_days)


# ---------- list pagination ----------
PAGE_SIZE = 25


def page_request(request: Request) -> tuple[int, int, int]:
    """(page, skip, limit). One extra row is fetched to detect a next page."""
    try:
        page = max(1, int(request.query_params.get("page", "1")))
    except (TypeError, ValueError):
        page = 1
    return page, (page - 1) * PAGE_SIZE, PAGE_SIZE + 1


def pager(rows: list, page: int, path: str, **params) -> dict:
    """Trim the extra row and build the previous/next page links."""
    has_next = len(rows) > PAGE_SIZE
    visible = rows[:PAGE_SIZE]
    return {
        "rows": visible,
        "page": page,
        "count": len(visible),
        "prev_url": with_query(path, page=page - 1, **params) if page > 1 else None,
        "next_url": with_query(path, page=page + 1, **params) if has_next else None,
        "has_prev": page > 1,
        "has_next": has_next,
    }


def csrf_error(request: Optional[Request] = None) -> HTMLResponse:
    if request is not None:
        security_logger.warning(
            "csrf rejected path=%s ip=%s",
            request.url.path, client_ip(request),
            extra={"request_id": getattr(request.state, "request_id", "-")},
        )
    return HTMLResponse(
        "<h1>400</h1><p>Форма устарела или запрос пришёл не с этого сайта. "
        "Обновите страницу и повторите.</p>",
        status_code=400,
    )


async def load_references(token: Optional[str]):
    _, clubs = await bff.get("/api/clubs/", token)
    _, storages = await bff.get("/api/storages/", token)
    _, categories = await bff.get("/api/categories/", token)
    return clubs or [], storages or [], categories or []


async def all_pages(path: str, token: Optional[str], page_size: int = 500,
                    **params) -> list:
    """Read every row of a paginated API list.

    Exports must not silently stop at the default page size, so they walk
    the pages until a short page arrives. This is an in-process ASGI call,
    so the extra round trips are cheap.
    """
    rows: list = []
    skip = 0
    while True:
        _, chunk = await bff.get(
            path, token, skip=skip, limit=page_size, **params)
        if not isinstance(chunk, list) or not chunk:
            break
        rows.extend(chunk)
        if len(chunk) < page_size:
            break
        skip += page_size
    return rows


def names_by_id(rows: list, field: str = "name") -> dict:
    return {row["id"]: row.get(field, "") for row in rows}
