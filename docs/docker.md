# Docker: тестовый деплой MyEquip

В репозитории есть `Dockerfile` и `docker-compose.yml`: приложение и MySQL
запускаются двумя контейнерами. Схему БД обновляет Alembic при старте
контейнера, фото и служебные файлы лежат в отдельных томах.

## Что создаётся

- `app` — FastAPI + веб-интерфейс на `python:3.12-slim`, работает не от root;
- `db` — MySQL 8.0 с `utf8mb4`, порт 3306 наружу не публикуется;
- тома `mysql_data`, `uploads`, `logs`, `instance`:
  - `mysql_data` — база;
  - `uploads` — фотографии (`/app/data`);
  - `logs` — файловые логи (`/app/logs`);
  - `instance` — первый код приглашения (`/app/instance/invite_code.txt`).

Контейнер приложения при старте ждёт MySQL, выполняет `alembic upgrade head`
и запускает Uvicorn на порту 8000.

## 1. Подготовка сервера

Нужны Docker Engine и плагин Compose:

```bash
docker --version
docker compose version
```

Скопируйте проект на сервер, например в `/opt/myequip`:

```bash
sudo mkdir -p /opt/myequip
sudo chown "$USER":"$USER" /opt/myequip
git clone <REPO_URL> /opt/myequip
cd /opt/myequip
```

## 2. Настройки

```bash
cp .env.docker.example .env
```

Заполните в `.env`:

- `MYSQL_ROOT_PASSWORD`, `MYSQL_PASSWORD`;
- `SECRET_KEY` и `PASSWORD_SALT`.

Секреты удобно сгенерировать так:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(48))"
```

`PASSWORD_SALT` нельзя менять после регистрации первого пользователя,
иначе перестанут подходить пароли.

Если в каталоге уже есть локальный `.env` от разработки, не перезаписывайте
его. Сохраните Docker-настройки отдельно, например в `.env.docker`, и
передавайте файл явно:

```bash
docker compose --env-file .env.docker up -d --build
```

## 3. Запуск

```bash
cd /opt/myequip
docker compose up -d --build
docker compose ps
curl -fsS http://127.0.0.1:8000/health
```

Первый запуск занимает несколько минут: собирается образ и инициализируется
MySQL.

Порт задаётся в `.env` переменной `APP_PORT` (по умолчанию 8000).

## 4. Первый руководитель

При пустой базе приложение создаёт одноразовый код приглашения и печатает
его в лог:

```bash
docker compose logs app | grep bootstrap
```

Код также лежит в томе:

```bash
docker compose exec app cat /app/instance/invite_code.txt
```

Зарегистрируйте первого руководителя на странице `/register`, затем удалите
файл:

```bash
docker compose exec app rm -f /app/instance/invite_code.txt
```

## 5. Проверка

```bash
curl -fsS http://127.0.0.1:8000/health
docker compose logs --tail=100 app
docker compose exec app alembic current
docker compose exec app alembic check
```

`alembic current` должен совпадать с последней миграцией, `alembic check`
должен ответить «No new upgrade operations detected».

Проверьте вручную: вход, создание клуба/склада/категории/вещи, выдачу и
возврат, загрузку фото.

## 6. Обновление

Сначала сделайте бэкап, затем пересоберите приложение:

```bash
cd /opt/myequip
deploy/docker-backup.sh

git pull
docker compose build app
docker compose up -d app
docker compose logs -f app
```

Миграции применяются автоматически в entrypoint. Если миграция падает,
контейнер не запустится — смотрите `docker compose logs app` и
восстанавливайте бэкап.

## 7. Бэкап и восстановление

Скрипт сохраняет дамп MySQL и архив фотографий:

```bash
deploy/docker-backup.sh
# или в свой каталог:
BACKUP_DIR=/var/backups/myequip deploy/docker-backup.sh
```

Файлы:

- `myequip-db-YYYYmmdd-HHMMSS.sql.gz`;
- `myequip-uploads-YYYYmmdd-HHMMSS.tar.gz`.

Старые файлы удаляются через `KEEP_DAYS` дней (по умолчанию 14).

Пример cron от пользователя, у которого есть доступ к Docker:

```cron
30 3 * * * cd /opt/myequip && BACKUP_DIR=/var/backups/myequip deploy/docker-backup.sh >> /var/log/myequip-backup.log 2>&1
```

Восстановление:

```bash
cd /opt/myequip
docker compose stop app

# база
gunzip -c /var/backups/myequip/myequip-db-20260101-033000.sql.gz \
  | docker compose exec -T db sh -c \
    'exec mysql -u"$MYSQL_USER" -p"$MYSQL_PASSWORD" "$MYSQL_DATABASE"'

docker compose up -d app

# фотографии
docker compose exec -T app tar -C /app -xzf - \
  < /var/backups/myequip/myequip-uploads-20260101-033000.tar.gz

curl -fsS http://127.0.0.1:8000/health
```

Храните бэкапы не только на том же сервере.

## 8. Логи и диагностика

```bash
docker compose ps
docker compose logs -f app
docker compose logs -f db
docker compose exec app tail -n 50 /app/logs/errors.log
```

Частые проблемы:

| Симптом | Что проверить |
| --- | --- |
| `app` перезапускается | `docker compose logs app`, доступность MySQL |
| `MYSQL_PASSWORD is required` | заполнен ли `.env` или передан `--env-file` |
| 502/сайт недоступен | `docker compose ps`, `APP_PORT`, фаервол |
| Фото не открываются | том `uploads`, права пользователя контейнера |
| Нет кода приглашения | `docker compose logs app`, том `instance` |

## 9. HTTPS и reverse proxy

Для теста можно открыть `http://IP:8000` напрямую. Для постоянной работы
поставьте nginx или Caddy перед контейнером и не публикуйте 8000 наружу.

При работе через прокси:

- `TRUST_PROXY=true`;
- `WEB_COOKIE_SECURE=true` только после того, как HTTPS реально работает;
- `FORWARDED_ALLOW_IPS` — адрес прокси (например, подсеть Docker-сети или
  IP nginx).

Пример nginx можно взять из `deploy/nginx-myequip.conf`, заменив
`proxy_pass` на адрес опубликованного порта приложения.

## 10. Остановка и удаление

```bash
# остановить, данные сохранить
docker compose down

# остановить и удалить базу, фото и логи — необратимо
docker compose down -v
```

Перед `down -v` обязательно сделайте бэкап.
