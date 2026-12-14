"""CSV import of people for the web UI.

The parser stays in the web layer on purpose: after it validates the shape
of the file, the page creates every person through ``POST /api/users/``.
Access checks, duplicate phones/emails and the database rules therefore
remain in one place, exactly like the single-person form.
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from email_validator import EmailNotValidError, validate_email

from app import labels

MAX_IMPORT_BYTES = 2 * 1024 * 1024
MAX_IMPORT_ROWS = 500

# Semicolon first: Excel with Russian regional settings writes CSV that way.
DELIMITERS = (";", ",", "\t")

TEMPLATE_HEADERS = (
    "Фамилия",
    "Имя",
    "Отчество",
    "Телефон",
    "Почта",
    "Дата рождения",
    "Статус",
)
TEMPLATE_EXAMPLE = (
    "Иванов",
    "Пётр",
    "Сергеевич",
    "+7 999 123-45-67",
    "petr@example.com",
    "15.05.1990",
    "Гость",
)

FIELD_ALIASES = {
    "фамилия": "surname",
    "surname": "surname",
    "имя": "name",
    "name": "name",
    "отчество": "last_name",
    "last name": "last_name",
    "lastname": "last_name",
    "телефон": "phone",
    "phone": "phone",
    "почта": "email",
    "email": "email",
    "e mail": "email",
    "дата рождения": "date_of_birth",
    "date of birth": "date_of_birth",
    "birth date": "date_of_birth",
    "статус": "status",
    "status": "status",
}

REQUIRED_FIELDS = ("surname", "name", "phone")
REQUIRED_LABELS = {
    "surname": "Фамилия",
    "name": "Имя",
    "phone": "Телефон",
}

_STATUS_BY_LABEL = {
    label.lower().replace("ё", "е"): code
    for code, label in labels.USER_STATUSES
}
_STATUS_CODES = {code for code, _label in labels.USER_STATUSES}


class UserImportError(ValueError):
    """A file-level problem: nothing can be imported until it is fixed."""


@dataclass
class ImportRow:
    line: int
    payload: dict


@dataclass
class RowError:
    line: int
    message: str


@dataclass
class ParsedFile:
    rows: list[ImportRow]
    errors: list[RowError]
    total: int


def template_csv() -> bytes:
    """A ready-to-edit template: UTF-8 BOM and semicolons for Excel."""
    buffer = io.StringIO()
    writer = csv.writer(
        buffer, delimiter=";", lineterminator="\r\n", quoting=csv.QUOTE_MINIMAL)
    writer.writerow(TEMPLATE_HEADERS)
    writer.writerow(TEMPLATE_EXAMPLE)
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")


def parse_csv(data: bytes) -> ParsedFile:
    """Validate the file and turn every usable line into an API payload."""
    if not data:
        raise UserImportError("Файл пуст")

    text = _decode(data)
    reader = csv.reader(
        io.StringIO(text, newline=""), delimiter=_delimiter(text))

    header = None
    for raw in reader:
        if any(cell.strip() for cell in raw):
            header = raw
            break
    if header is None:
        raise UserImportError("В файле нет строки с названиями колонок")

    columns = _columns(header)
    missing = [
        REQUIRED_LABELS[field]
        for field in REQUIRED_FIELDS
        if field not in columns
    ]
    if missing:
        raise UserImportError(
            "В файле нет обязательных колонок: " + ", ".join(missing))

    rows: list[ImportRow] = []
    errors: list[RowError] = []
    total = 0

    for raw in reader:
        if not any(cell.strip() for cell in raw):
            continue
        total += 1
        if total > MAX_IMPORT_ROWS:
            raise UserImportError(
                f"Слишком много строк: за один раз можно загрузить "
                f"не больше {MAX_IMPORT_ROWS}")
        line = reader.line_num
        values = {
            field: (raw[index].strip() if index < len(raw) else "")
            for field, index in columns.items()
        }
        missing_values = [
            REQUIRED_LABELS[field]
            for field in REQUIRED_FIELDS
            if not values.get(field)
        ]
        if missing_values:
            errors.append(RowError(
                line, "не заполнено: " + ", ".join(missing_values)))
            continue

        try:
            rows.append(ImportRow(line, _payload(values)))
        except ValueError as exc:
            errors.append(RowError(line, str(exc)))

    return ParsedFile(rows=rows, errors=errors, total=total)


def normalize_phone(value: str) -> str:
    """A phone in a predictable shape, tolerating Excel's numeric cells.

    ``+7 999 123-45-67``, ``8 (999) 123-45-67`` and the number Excel may
    store after dropping the plus all become ``+79991234567``.
    """
    cleaned = re.sub(r"[\s()\-]", "", (value or "").strip())
    if not cleaned:
        return ""
    if re.fullmatch(r"8\d{10}", cleaned):
        return "+7" + cleaned[1:]
    if re.fullmatch(r"7\d{10}", cleaned):
        return "+" + cleaned
    if re.fullmatch(r"\d{10}", cleaned):
        return "+7" + cleaned
    return cleaned


def parse_status(value: str) -> str:
    text = (value or "").strip()
    if not text:
        return "guest"
    key = text.lower().replace("ё", "е")
    if key in _STATUS_CODES:
        return key
    if key in _STATUS_BY_LABEL:
        return _STATUS_BY_LABEL[key]
    allowed = ", ".join(label for _code, label in labels.USER_STATUSES)
    raise ValueError(f"статус должен быть одним из: {allowed}")


def parse_birth_date(value: str) -> Optional[str]:
    text = (value or "").strip()
    if not text:
        return None
    for fmt in ("%d.%m.%Y", "%d.%m.%y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    raise ValueError("дата рождения должна быть в формате ДД.ММ.ГГГГ")


def _payload(values: dict) -> dict:
    for field, label, limit in (
        ("surname", "Фамилия", 100),
        ("name", "Имя", 100),
        ("last_name", "Отчество", 100),
    ):
        if len(values.get(field, "")) > limit:
            raise ValueError(f"{label}: не длиннее {limit} символов")

    phone = normalize_phone(values["phone"])
    if len(phone) > 20:
        raise ValueError("телефон: не длиннее 20 символов")

    payload = {
        "name": values["name"],
        "surname": values["surname"],
        "phone": phone,
        "status": parse_status(values.get("status", "")),
    }
    if values.get("last_name"):
        payload["last_name"] = values["last_name"]
    if values.get("email"):
        payload["email"] = _email(values["email"])
    birth_date = parse_birth_date(values.get("date_of_birth", ""))
    if birth_date:
        payload["date_of_birth"] = birth_date
    return payload


def _email(value: str) -> str:
    if len(value) > 120:
        raise ValueError("почта: не длиннее 120 символов")
    try:
        return validate_email(value, check_deliverability=False).normalized
    except EmailNotValidError:
        raise ValueError("некорректный адрес почты") from None


def _columns(header: list[str]) -> dict[str, int]:
    columns: dict[str, int] = {}
    for index, cell in enumerate(header):
        field = FIELD_ALIASES.get(_key(cell))
        if field and field not in columns:
            columns[field] = index
    return columns


def _key(value: str) -> str:
    return re.sub(r"[\s_]+", " ", (value or "").replace("\ufeff", "").strip().lower())


def _delimiter(text: str) -> str:
    first_line = next(
        (line for line in text.splitlines() if line.strip()), "")
    return max(DELIMITERS, key=first_line.count)


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise UserImportError(
        "Файл должен быть в кодировке UTF-8 или Windows-1251")
