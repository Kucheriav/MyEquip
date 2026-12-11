"""Human-readable labels shared by the web UI (and reusable by the GUI).

Status codes are stored in the DB in English; both clients show them in
Russian. Keeping the dictionaries here means the desktop GUI and the web
app cannot drift apart.
"""

STATUS_LABELS = {
    # Item / distribution statuses
    "available": "Доступен",
    "issued": "Выдан",
    "extended": "Продлён",
    "maintenance": "В ремонте",
    "lost": "Потерян",
    "returned": "Возвращён",
    # User statuses
    "guest": "Гость",
    "unverified": "Не подтверждён",
    "full": "Подтверждён",
}

ROLE_LABELS = {
    "leader": "Руководитель",
    "storekeeper": "Завхоз",
    "tourist": "Турист",
}

STAFF_ROLES = ("leader", "storekeeper")

OVERDUE_LABEL = "Просрочено"

# Column headers for the downloadable lists. Both formats (CSV for Excel
# and JSON) share them so the web UI and any future consumer stay in sync.
EXPORT_ITEM_HEADERS = (
    "ID",
    "Наименование",
    "Модель",
    "Клуб",
    "Категория",
    "Склад",
    "Статус",
    "Серийный номер",
    "Свойства",
    "Кому выдано",
    "Срок возврата",
    "Просрочено, дн.",
)
EXPORT_ACTIVE_HEADERS = (
    "ID выдачи",
    "ID вещи",
    "Наименование",
    "Модель",
    "Клуб",
    "Склад",
    "Кому выдано",
    "Телефон",
    "Кто выдал",
    "Дата выдачи",
    "Срок возврата",
    "Просрочено, дн.",
    "Комментарий",
)

# Statuses a user can pick in a form, in display order
ITEM_STATUSES = ("available", "issued", "maintenance", "lost")
USER_STATUSES = (
    ("guest", STATUS_LABELS["guest"]),
    ("unverified", STATUS_LABELS["unverified"]),
    ("full", STATUS_LABELS["full"]),
)


def translate_status(status):
    return STATUS_LABELS.get(status, status if isinstance(status, str) else "")


def translate_role(role):
    return ROLE_LABELS.get(role, role if isinstance(role, str) else "")
