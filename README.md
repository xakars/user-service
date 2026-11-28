# user-service

Аккаунты Safar: покупатели витрины и сотрудники админки. Регистрация, подтверждение почты, вход, JWT, профиль, приглашения сотрудников, письма.

Стек: FastAPI, SQLAlchemy 2 (async) + asyncpg, Postgres, Alembic, Argon2, PyJWT (EdDSA / Ed25519), structlog, OpenTelemetry. Python 3.14, зависимости через `uv`.

## Место в системе

- **Организации** живут в `safar-tour`. Он копирует их сюда через внутренний API (`PUT /internal/organizations/{id}`). id организации здесь тот же, что в safar-tour. Перезалить все организации: `python -m frontend_api.organizations.sync_user_service` из `safar-tour/src`.
- **Покупатель** принадлежит одной организации. Один email в двух организациях — два независимых аккаунта.
- **Сотрудник** — отдельная таблица (`staff_users`): email уникален глобально, в организацию попадает только по приглашению, роль `owner` или `manager`. Администратор платформы (`is_platform_admin`) работает в любой организации с правами owner.
- **Токены** подписывает приватный ключ этого сервиса. `safar-tour` проверяет их публичным ключом и сверяет claim `org` с `organization_id` запроса.

## JWT

| Claim | Покупатель | Сотрудник |
|---|---|---|
| `iss` | `user-service` | `user-service` |
| `aud` | `safar-storefront` | `safar-admin` |
| `sub` | id пользователя | id сотрудника |
| `org` | организация | выбранная организация |
| прочее | `email`, `email_verified` | `role` |
| `type` | `access` / `refresh` | `access` / `refresh` |

Ключ один на оба типа, различает их только `aud`: токен покупателя не пройдёт в админке и наоборот.

Refresh-токены хранятся в БД и ротируются: каждый `refresh` отзывает старый токен. Повтор уже использованного токена отзывает всю цепочку. Для сотрудников есть исключение на `STAFF_REFRESH_REUSE_GRACE_SECONDS`: две вкладки админки одновременно обновляют сессию, повтор в этом окне получает `409` и цепочку не отзывает.

Access-токен сотрудника короче (`STAFF_ACCESS_TOKEN_EXPIRE_MINUTES`, по умолчанию 15 мин): снятая роль перестаёт действовать не позже чем через это время.

## API

Полная схема — `/docs` у запущенного сервиса.

**Покупатели** (`organization_id` в теле запроса):

| Метод | Путь | Что делает |
|---|---|---|
| POST | `/auth/register` | Регистрация, отправляет письмо подтверждения |
| POST | `/auth/verify` | Подтверждение почты токеном из письма |
| POST | `/auth/verify/resend` | Повтор письма. Всегда `202`, с паузой `EMAIL_RESEND_COOLDOWN_SECONDS` |
| POST | `/auth/login` | Вход, пара токенов |
| POST | `/auth/refresh` | Ротация refresh-токена |
| POST | `/auth/logout` | Отзыв refresh-токена и его цепочки |
| GET / PATCH | `/users/me` | Профиль (Bearer access-токен) |

**Сотрудники** (`/staff`):

| Метод | Путь | Что делает |
|---|---|---|
| POST | `/staff/auth/login`, `/refresh`, `/logout` | Сессия админки |
| GET | `/staff/me` | Сотрудник и его организации |
| POST | `/staff/password/forgot`, `/password/reset` | Сброс пароля по ссылке из письма |
| GET | `/staff/invitations/{token}` | Данные приглашения для страницы принятия |
| POST | `/staff/invitations/accept` | Принять приглашение, задать пароль |
| GET / PATCH / DELETE | `/staff/organizations/{id}/members[/{staff_user_id}]` | Сотрудники организации |
| GET / POST / DELETE | `/staff/organizations/{id}/invitations[/{invitation_id}]` | Приглашения |

**Внутренний** (заголовок `X-Internal-Api-Key`, без `INTERNAL_API_KEY` отвечает `503`):

| Метод | Путь | Что делает |
|---|---|---|
| PUT | `/internal/organizations/{id}` | Создать или обновить организацию. Идемпотентно |
| GET | `/internal/organizations/{id}` | Прочитать организацию |

**Служебное:** `GET /health` — проверка процесса и БД.

Эндпоинты не выдают, существует ли email: вход тратит время на проверку пароля даже для несуществующего пользователя, `verify/resend` и `password/forgot` всегда отвечают одинаково.

## Локальный запуск

Нужны `uv`, Docker и `openssl`.

```bash
cp .env.example .env
```

В `.env` для разработки: `APP_ENV=development`, `DATABASE_URL=postgresql+asyncpg://USER:PASSWORD@localhost:5432/user_service_db`, `POSTGRES_*` под тот же логин, `SMTP_HOST=localhost`, `SMTP_PORT=1025`, `SMTP_STARTTLS=false`, `JWT_ALGORITHM=EdDSA`. Если observability-стек из `../observability` не запущен — `ENABLE_TRACING=false` и пустой `LOG_FILE`.

Postgres и Mailpit (SMTP `:1025`, веб-интерфейс писем http://localhost:8025):

```bash
docker compose up -d
```

Ключи Ed25519. Папка `cert/` в `.gitignore`:

```bash
mkdir -p cert && openssl genpkey -algorithm ed25519 -out cert/private_key.pem && openssl pkey -in cert/private_key.pem -pubout -out cert/public_key.pem
```

Содержимое PEM-файлов кладётся в `.env` целиком, в кавычках, с переводами строк: приватный — в `JWT_SECRET_KEY`, публичный — в `JWT_PUB_KEY`. Тот же публичный ключ нужен `safar-tour`.

Зависимости, миграции, запуск на `:8001`:

```bash
uv sync
```

```bash
uv run alembic upgrade head
```

```bash
uv run make run
```

Чтобы покупатели могли регистрироваться, нужна организация: задайте одинаковый `INTERNAL_API_KEY` здесь и в `safar-tour` и запустите синхронизацию из safar-tour (см. выше).

### Первый администратор платформы

```bash
uv run python -m app.cli create-platform-admin --email ops@example.com --full-name "Ops"
```

Пароль в аргументах не передаётся: команда печатает одноразовую ссылку на `{ADMIN_URL}/invite?token=...`, по ней человек задаёт пароль сам. Для существующего сотрудника команда только выдаёт права.

## Письма

Ссылки в письмах покупателям ведут на `site_url` организации (`{site_url}/{locale}/verify-email?token=...`), отправитель — `mail_from` организации или `MAIL_FROM`. Письма сотрудникам ведут на `ADMIN_URL`. Язык письма — `locale` пользователя: `en`, `ru`, `ky`. В БД хранится только SHA-256 токенов из писем.

## Настройки

Все переменные с комментариями — в [.env.example](.env.example), значения по умолчанию — в [app/config.py](app/config.py). Обязательные: `DATABASE_URL`, `JWT_SECRET_KEY`, `JWT_PUB_KEY`.

`APP_ENV=development` включает цветные логи и SQL в логе, любое другое значение — JSON-логи. Каждый запрос получает `X-Request-ID` (входящий принимается, если похож на идентификатор), он попадает в логи и в ответ.

## Миграции

```bash
uv run alembic revision --autogenerate -m "описание"
```

```bash
uv run alembic upgrade head
```

URL базы Alembic берёт из `DATABASE_URL`. Файлы — в `alembic/versions/`, имя начинается с даты.

## Тесты и линтер

Тестам нужен запущенный Postgres. Они пересоздают базу `<имя из DATABASE_URL>_test` (или `TEST_DATABASE_URL`) и прогоняют миграции. С базой без суффикса `_test` не запустятся.

```bash
uv run pytest
```

```bash
uv run make lint
```

`make format` — автоисправление ruff. Pre-commit (`uv run pre-commit install`) проверяет размер файлов, editorconfig и ruff.
