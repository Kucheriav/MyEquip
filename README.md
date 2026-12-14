# MyEquip

Учёт снаряжения клуба: FastAPI + MySQL, веб-интерфейс на Jinja2/HTMX и
настольный клиент на PyQt6. Одна и та же бизнес-логика в `/api`; веб
ходит в неё через `httpx.ASGITransport`, GUI — по HTTP.

## Возможности

- клубы, склады, категории и свойства снаряжения;
- выдача, возврат, перемещения и поломки;
- роли: руководитель, завхоз, турист; доступ по членству в клубе;
- карточка снаряжения с фотографиями и историей;
- регистрация только по одноразовым приглашениям;
- массовая загрузка людей из CSV на вкладке «Люди»: шаблон, проверка
  строк и отчёт об ошибках;
- адаптивная вёрстка для телефона.

## Локальный запуск

```bash
python -m venv .venv
.venv/bin/pip install -r requirements-dev.txt   # Windows: .venv\Scripts\pip
cp .env.example .env                            # заполнить DB_* и секреты
.venv/bin/uvicorn app.main:app --reload
```

Откройте `http://127.0.0.1:8000/`. На пустой базе в корне появится
`invite_code.txt` с кодом первого руководителя.

Настольный клиент (сервер должен быть запущен):

```bash
.venv/bin/python gui/main.py
```

## Тесты

Нужны пустая тестовая база и свежий `invite_code.txt`:

```bash
# сервер на 8001 с DB_NAME=my_equip_test, LOG_DIR=logs_test, DATA_DIR=data_test
.venv/bin/python scripts/smoke_test.py http://127.0.0.1:8001
.venv/bin/python scripts/web_smoke.py http://127.0.0.1:8001
```

## Docker

Приложение и MySQL можно запустить через Docker Compose:

```bash
cp .env.docker.example .env
# заполнить секреты
docker compose up -d --build
```

Подробно: [docs/docker.md](docs/docker.md).

## Деплой

Пошаговая инструкция: [docs/deploy.md](docs/deploy.md). Схема БД
управляется Alembic (`alembic upgrade head`; на существующей базе —
однократный `alembic stamp head`). Готовые файлы — в `deploy/`:
systemd-юниты, nginx и ежедневный бэкап (`scripts/backup.py`).

Зависимости разделены: `requirements.txt` — сервер,
`requirements-gui.txt` — рабочее место, `requirements-dev.txt` — тесты.
