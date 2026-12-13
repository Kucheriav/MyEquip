# Деплой MyEquip на VPS

Пошаговая инструкция для одного сервера: Ubuntu 24.04, MySQL, nginx,
systemd и Let's Encrypt. Приложение запускается одним воркером uvicorn
на `127.0.0.1:8000`, наружу смотрит только nginx.

В примерах замените:

- `equip.example.com` — ваш домен (A-запись уже должна указывать на VPS);
- `myequip` — системный пользователь;
- `/srv/myequip` — каталог проекта;
- пароли и секреты — на свои.

## 1. Что понадобится

- VPS с Ubuntu 24.04 и SSH-доступом;
- домен и A-запись на IP сервера;
- открытые порты 22, 80, 443;
- этот репозиторий (git clone или архив).

## 2. Подготовка сервера

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip git nginx \
    mysql-server mysql-client certbot python3-certbot-nginx

# If mysql-client is unavailable in your release, use default-mysql-client.
sudo adduser --system --group --home /srv/myequip --no-create-home myequip
sudo mkdir -p /srv/myequip
sudo chown myequip:myequip /srv/myequip
```

MySQL на Ubuntu слушает `127.0.0.1` по умолчанию. Не открывайте 3306
наружу.

## 3. База данных

```bash
sudo mysql
```

```sql
CREATE DATABASE my_equip_db
  CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'myequip'@'localhost' IDENTIFIED BY 'СЛОЖНЫЙ_ПАРОЛЬ';
GRANT ALL PRIVILEGES ON my_equip_db.* TO 'myequip'@'localhost';
FLUSH PRIVILEGES;
```

Приложению нужны права на создание таблиц при первом запуске и на
чтение при бэкапе, поэтому права ограничены одной базой, но полные.

## 4. Код и виртуальное окружение

```bash
sudo -u myequip git clone <URL_РЕПОЗИТОРИЯ> /srv/myequip
cd /srv/myequip
sudo -u myequip python3 -m venv .venv
sudo -u myequip .venv/bin/pip install --upgrade pip
sudo -u myequip .venv/bin/pip install -r requirements.txt
```

`requirements.txt` — только сервер. PyQt6 и `requests` нужны лишь
рабочему месту (`requirements-gui.txt`), на VPS их ставить не нужно.

## 5. Настройки `.env`

```bash
cd /srv/myequip
sudo -u myequip cp .env.example .env
sudo -u myequip chmod 600 .env
sudo -u myequip nano .env
```

Обязательно:

- `DB_USER`, `DB_PASSWORD`, `DB_HOST=127.0.0.1`, `DB_PORT=3306`,
  `DB_NAME=my_equip_db`;
- `PASSWORD_SALT` и `SECRET_KEY` — две разные случайные строки:

  ```bash
  python3 -c "import secrets; print(secrets.token_urlsafe(48))"
  ```

- `AUTH_ENABLED=true` — без этого API работает анонимно;
- `TRUST_PROXY=true` — клиентский IP берётся из `X-Forwarded-For` nginx;
- `WEB_COOKIE_SECURE=true` — **только после** того, как заработал HTTPS
  (иначе браузер не пришлёт cookie и вход будет сбрасываться);
- `DATA_DIR=data` — сюда попадут фотографии, каталог входит в бэкап;
- `AUTO_CREATE_TABLES=false` — схему применяет Alembic, а не приложение.

`PASSWORD_SALT` нельзя менять после регистрации первого пользователя:
пароли перестанут проверяться.

## 6. Схема БД и первый запуск

Схемой управляет Alembic. На чистой базе:

```bash
cd /srv/myequip
sudo -u myequip .venv/bin/alembic upgrade head
sudo -u myequip .venv/bin/alembic current
```

Команда создаст все таблицы и служебную `alembic_version`. Убедитесь, что
в `.env` стоит `AUTO_CREATE_TABLES=false`: приложение не должно менять
схему само.

Если база уже существовала до подключения Alembic (таблицы созданы
старым `create_all`), **не** выполняйте `upgrade`, а один раз отметьте
текущую ревизию и проверьте отсутствие расхождений:

```bash
sudo -u myequip .venv/bin/alembic stamp head
sudo -u myequip .venv/bin/alembic check   # No new upgrade operations detected
```

Перед любым изменением схемы делайте бэкап (шаг 10).

Затем проверьте запуск и наличие кода первого руководителя:

```bash
cd /srv/myequip
sudo -u myequip .venv/bin/uvicorn app.main:app \
    --host 127.0.0.1 --port 8000 --workers 1
```

На пустой базе в каталоге проекта появляется `invite_code.txt`:

```bash
sudo -u myequip cat /srv/myequip/invite_code.txt
curl -fsS http://127.0.0.1:8000/health
```

Остановите временный uvicorn (`Ctrl+C`). Регистрация первого
руководителя выполняется после настройки nginx и HTTPS (шаг 8), чтобы
пароль и сессия сразу шли по защищённому каналу.

## 7. systemd

```bash
sudo cp /srv/myequip/deploy/myequip.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now myequip
sudo systemctl status myequip --no-pager
curl -fsS http://127.0.0.1:8000/health
```

Юнит запускает один воркер (`--workers 1`) — так задумано: фоновых
задач нет, а in-memory состояние (CSRF, flash) не требует масштабирования.
`--proxy-headers` и `--forwarded-allow-ips=127.0.0.1` разрешают uvicorn
доверять заголовкам только от локального nginx.

Логи приложения лежат в `/srv/myequip/logs/`:

- `app.log` — INFO и выше;
- `errors.log` — только ошибки с traceback;
- `security.log` — входы, 401/403, CSRF.

Ротация ежедневная, хранение 14 дней. `journalctl` дублирует stdout:

```bash
sudo journalctl -u myequip -n 100 --no-pager
sudo tail -f /srv/myequip/logs/app.log
```

## 8. nginx и HTTPS

```bash
sudo cp /srv/myequip/deploy/nginx-myequip.conf /etc/nginx/sites-available/myequip
sudo nano /etc/nginx/sites-available/myequip   # server_name
sudo ln -s /etc/nginx/sites-available/myequip /etc/nginx/sites-enabled/myequip
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t
sudo systemctl reload nginx
```

Проверьте `http://equip.example.com` — должна открыться страница входа.
Затем выпустите сертификат:

```bash
sudo certbot --nginx -d equip.example.com
```

Certbot сам добавит `listen 443`, пути к сертификату и редирект с HTTP.
Проверьте продление:

```bash
sudo certbot renew --dry-run
```

После того как HTTPS работает, включите защищённую cookie:

```bash
sudo -u myequip nano /srv/myequip/.env   # WEB_COOKIE_SECURE=true
sudo systemctl restart myequip
```

`client_max_body_size 8m` в nginx соответствует `PHOTO_MAX_MB=5` плюс
накладные расходы multipart. Если увеличите лимит фото, поднимите и его.

### Регистрация первого руководителя

```bash
sudo -u myequip cat /srv/myequip/invite_code.txt
```

Откройте `https://equip.example.com/register`, введите код и создайте
первого руководителя. Код одноразовый; после регистрации удалите файл:

```bash
sudo -u myequip rm /srv/myequip/invite_code.txt
```

Затем создайте клуб, склады, категории и проверьте выдачу/возврат вещи.

## 9. Файрвол

```bash
sudo ufw allow OpenSSH
sudo ufw allow 'Nginx Full'
sudo ufw enable
sudo ufw status
```

Порты 8000 и 3306 наружу не открываются.

## 10. Бэкапы

Бэкап включает дамп MySQL и каталог `data/` с фотографиями. Скрипт
читает пароль из `.env` и передаёт его mysqldump через временный файл
с правами 0600, поэтому пароль не виден в `ps`.

```bash
sudo install -d -m 700 -o root -g root /var/backups/myequip
sudo cp /srv/myequip/deploy/myequip-backup.service /etc/systemd/system/
sudo cp /srv/myequip/deploy/myequip-backup.timer /etc/systemd/system/
sudo systemctl daemon-reload

# проверка прямо сейчас
sudo systemctl start myequip-backup.service
sudo journalctl -u myequip-backup.service -n 20 --no-pager
ls -lh /var/backups/myequip

# ежедневно в 03:30
sudo systemctl enable --now myequip-backup.timer
systemctl list-timers myequip-backup.timer
```

Файлы:

- `myequip-db-YYYYmmdd-HHMMSS.sql.gz`;
- `myequip-uploads-YYYYmmdd-HHMMSS.tar.gz`.

Хранятся 14 дней (`--keep-days`). Каталог `/var/backups/myequip` должен
существовать до запуска юнита — это делает `install -d` выше.

Бэкап на том же диске не защищает от потери сервера. Настройте выгрузку
наружу, например:

```bash
sudo apt install -y rclone
rclone config          # удалённое хранилище
# затем в cron от root или в отдельный timer:
rclone sync /var/backups/myequip remote:myequip-backups
```

### Восстановление

```bash
sudo systemctl stop myequip

# база (таблицы перезаписываются, база должна существовать)
gunzip -c /var/backups/myequip/myequip-db-20260101-033000.sql.gz \
  | mysql -u myequip -p my_equip_db

# фотографии
sudo tar -xzf /var/backups/myequip/myequip-uploads-20260101-033000.tar.gz \
  -C /srv/myequip

sudo chown -R myequip:myequip /srv/myequip/data
sudo systemctl start myequip
curl -fsS http://127.0.0.1:8000/health
```

## 11. Обновления

```bash
sudo systemctl start myequip-backup.service   # свежий бэкап
cd /srv/myequip
sudo -u myequip git pull
sudo -u myequip .venv/bin/pip install -r requirements.txt
sudo -u myequip .venv/bin/alembic upgrade head
sudo -u myequip .venv/bin/alembic check
sudo systemctl restart myequip
curl -fsS http://127.0.0.1:8000/health
```

`alembic check` должен ответить «No new upgrade operations detected».
Если он показывает операции, значит модель изменили без миграции —
деплой останавливается, пока миграция не добавлена.

После обновления проверьте `/srv/myequip/logs/errors.log`. Если появился
`errors.log` — откатитесь на предыдущий коммит и восстановите бэкап.

### Откат релиза моделей и партий

Релиз `v0.4-models` (ветка `feature/equipment-models`) добавляет только
необязательное поле `items.model` и новые API-методы. Старый код не знает
про модель, но лишняя колонка ему не мешает, поэтому откат кода и откат
схемы — разные операции.

Откат только кода (безопасный, данные сохраняются):

```bash
cd /srv/myequip
sudo -u myequip git log --oneline -5          # найти merge-коммит релиза
sudo -u myequip git revert -m 1 <MERGE_SHA>   # отменить изменения релиза
sudo systemctl restart myequip
curl -fsS http://127.0.0.1:8000/health
```

После отката кода **не выполняйте** `alembic downgrade`: колонка `model`
и её индекс остаются в базе, старый код их просто не читает. Созданные
партии, выдачи и перемещения сохраняются; в старом интерфейсе единицы
снова видны поштучно по своим названиям.

Полный откат схемы (`alembic downgrade 0001_initial`) удаляет `model` и
потеряет привязку единиц к моделям. Его допустимо делать только на
тестовой базе. Если он всё же выполнен на проде, вернуть колонку можно
командой `alembic upgrade head`, но значения модели будут заполнены из
названий, а не восстановлены — тогда нужен бэкап из шага 10.

Проверка после отката:

```bash
sudo -u myequip .venv/bin/alembic current     # должна остаться 0002_item_model
sudo -u myequip .venv/bin/alembic check       # No new upgrade operations detected
sudo journalctl -u myequip -n 50 --no-pager
```

### Релиз дублирования и удаления (без миграций)

Релиз `v0.5-items` добавляет `POST /api/items/{id}/duplicate` и защиту
удаления. Схема БД не меняется, поэтому:

- откат кода безопасен и не требует `alembic downgrade`: созданные копии
  остаются обычными вещами, а скопированные файлы фото — в `data/uploads`;
- копия получает свойства и фото оригинала, пустой серийный номер и статус
  «Доступен»; историю выдачи/перемещений/поломок копия не наследует;
- удалить можно только вещь без истории и только руководителю клуба;
  вещь с выдачами, перемещениями или поломками API отклоняет с сообщением
  «У вещи есть история…». Вместо удаления отметьте её как «Потеряно».

Если после отката кода нужно удалить копию, сделанную новой версией,
используйте API/старый интерфейс: схема и файлы полностью совместимы.

### Релиз фото-библиотеки и стандартных фото (миграция 0003)

Релиз `v0.6-photos` добавляет общую библиотеку фото и стандартное фото
категории:

- таблицу `media_assets` (файл, клуб, имя, тип, размер, автор загрузки);
- `categories.standard_asset_id` — своё стандартное фото категории;
- `item_photos.asset_id` — ссылку фото вещи на запись библиотеки.

Миграция `0003_media_assets` также создаёт `media_assets` для всех уже
загруженных фото и заполняет `item_photos.asset_id`. Сами файлы не
перемещаются: старые фото остаются в `data/uploads/items/...`, новые
пишутся в `data/uploads/assets/<club_id>/...`.

Откат только кода (безопасный, без потери данных):

```bash
cd /srv/myequip
sudo -u myequip git log --oneline -5          # найти коммит релиза
sudo -u myequip git revert <RELEASE_SHA>      # или checkout предыдущего тега
sudo systemctl restart myequip
curl -fsS http://127.0.0.1:8000/health
```

Старый код не знает о `media_assets` и `standard_asset_id`, но лишние
таблица и колонки ему не мешают. У фото вещи по-прежнему заполнен
`file_path`, поэтому картинки продолжают открываться. Учтите:

- **при активном откате не удаляйте фото.** Старый код удаляет файл по
  `file_path` и не проверяет, что тот же файл используют другие вещи или
  стандарт категории. Одно такое удаление сломает остальные карточки;
- стандартные фото категорий в старом интерфейсе не показываются и новым
  вещам не назначаются — это ожидаемо;
- новые вещи, созданные после отката, не получат стандартное фото, пока
  снова не включить новую версию.

`alembic downgrade 0002_item_model` (полный откат схемы) удаляет
`media_assets`, `categories.standard_asset_id` и `item_photos.asset_id`.
Файлы в `data/uploads` при этом не удаляются, а `item_photos.file_path`
остаётся, поэтому уже загруженные фото продолжают отдаваться. Но связи
«стандарт категории» теряются, а записи библиотеки придётся создавать
заново бэкфиллом: после повторного `alembic upgrade head` миграция
соберёт ассеты только по существующим `item_photos`, стандартные фото
категорий будут сброшены. Полный откат схемы на проде делайте только
после бэкапа из шага 10.

Проверка после отката кода:

```bash
sudo -u myequip .venv/bin/alembic current     # должна остаться 0003_media_assets
sudo -u myequip .venv/bin/alembic check       # No new upgrade operations detected
sudo journalctl -u myequip -n 50 --no-pager
```

### Релиз выдачи по экземплярам (без миграций)

Релиз `v0.7-issue-units` меняет только API и веб-интерфейс, схема БД не
меняется:

- `POST /api/distributions/units` принимает `item_ids` и создаёт отдельную
  выдачу для каждой выбранной единицы. Все единицы должны принадлежать
  одному клубу; получатель — членом этого клуба, выдающий — руководителем
  или завхозом. Повторная выдача занятой единицы отклоняется;
- в разделе «Снаряжение» появились отметки единиц и кнопка «Выдать
  отмеченные», а у модели — выдача количеством через прежний
  `POST /api/distributions/batch`;
- раздел «Выдачи» остаётся журналом: форма выдачи убрана, вместо неё
  ссылки в «Снаряжение» с фильтром «Доступно». Возвраты и приём партией
  работают как раньше.

Откат кода безопасен: новые выдачи — обычные записи `distributions`, а
статусы вещей уже синхронизированы. Старый интерфейс продолжит работать с
теми же данными. `alembic downgrade` для этого релиза не требуется.

Проверка после отката кода:

```bash
sudo -u myequip .venv/bin/alembic current     # должна остаться 0003_media_assets
sudo -u myequip .venv/bin/alembic check       # No new upgrade operations detected
sudo journalctl -u myequip -n 50 --no-pager
```

## 12. Диагностика

| Симптом | Что проверить |
| --- | --- |
| 502 от nginx | `systemctl status myequip`, `journalctl -u myequip -n 50` |
| Вход сбрасывается | `WEB_COOKIE_SECURE=true` без HTTPS, домен в `server_name` |
| 401 на всех страницах | `AUTH_ENABLED`, `SECRET_KEY`, время на сервере |
| Не грузятся фото | права на `data/`, `client_max_body_size`, `DATA_DIR` |
| В логах неверный IP | `TRUST_PROXY=true` и заголовки nginx |
| Нет писем/кодов | коды приглашений выдаются в вебе, почта не используется |

## 13. Чек-лист приёмки

- [ ] `https://домен/health` возвращает `{"status":"ok"}`;
- [ ] HTTP редиректит на HTTPS;
- [ ] `/` ведёт на `/app/items`, неавторизованный — на `/login`;
- [ ] регистрация по первому инвайту работает, файл `invite_code.txt` удалён;
- [ ] вход, создание клуба/склада/категории/вещи, выдача и возврат;
- [ ] загрузка фото, миниатюра в списке, удаление фото;
- [ ] `AUTH_ENABLED=true`, `TRUST_PROXY=true`, `WEB_COOKIE_SECURE=true`;
- [ ] `alembic current` совпадает с `alembic heads`, `alembic check` чист;
- [ ] `ufw` закрывает 8000 и 3306;
- [ ] бэкап создаётся и восстанавливается на тестовой базе;
- [ ] `errors.log` отсутствует или пуст;
- [ ] `certbot renew --dry-run` проходит.
