# Full Stack FastAPI Template

Каркас: fastapi/full-stack-fastapi-template (MIT)

[![Test Docker Compose](../../actions/workflows/test-docker-compose.yml/badge.svg)](../../actions/workflows/test-docker-compose.yml)
[![Test Backend](../../actions/workflows/test-backend.yml/badge.svg)](../../actions/workflows/test-backend.yml)

## Technology Stack and Features

- ⚡ [**FastAPI**](https://fastapi.tiangolo.com) for the Python backend API.
  - 🧰 [SQLModel](https://sqlmodel.tiangolo.com) for the Python SQL database interactions (ORM).
  - 🔍 [Pydantic](https://docs.pydantic.dev), used by FastAPI, for the data validation and settings management.
  - 💾 [PostgreSQL](https://www.postgresql.org) as the SQL database.
- 🚀 [React](https://react.dev) for the frontend.
  - 🧩 Built into the backend application and served by FastAPI on the same domain as the API.
  - 💃 Using TypeScript, hooks, [Vite](https://vitejs.dev), and other parts of a modern frontend stack.
  - 🎨 [Tailwind CSS](https://tailwindcss.com) and [shadcn/ui](https://ui.shadcn.com) for the frontend components.
  - 🤖 An automatically generated frontend client.
  - 🧪 [Playwright](https://playwright.dev) for end-to-end testing.
  - 🦇 Dark mode support.
- ☁️ [FastAPI Cloud](https://fastapicloud.com) for deployment.
- 🐋 [Docker Compose](https://www.docker.com) for local services and self-hosted deployment.
  - 📞 [Traefik](https://traefik.io) as a reverse proxy with automatic HTTPS.
- 🔒 Secure password hashing by default.
- 🔑 JWT (JSON Web Token) authentication.
- 📫 Email-based password recovery.
- ✉️ [React Email](https://react.email) for email templates.
- 📬 [Mailpit](https://mailpit.axllent.org) for local email testing during development.
- ✅ Tests with [Pytest](https://pytest.org).
- 🏭 CI (continuous integration) and CD (continuous deployment) based on GitHub Actions.

### Dashboard Login

![Dashboard login screenshot](img/login.png)

### Dashboard - Admin

![Admin dashboard screenshot](img/dashboard.png)

### Dashboard - Items

![Items dashboard screenshot](img/dashboard-items.png)

### Dashboard - Dark Mode

![Dark mode dashboard screenshot](img/dashboard-dark.png)

### React Email Templates

![Email templates screenshot](img/react-email.png)

### Mailpit - Local Email Testing

![Mailpit screenshot](img/mailpit.png)

### Interactive API Documentation

![API docs](img/docs.png)

## How to Use It

Click the **Use this template** button at the top of this page to create a new repository.

## Backend Development

Backend docs: [backend/README.md](./backend/README.md).

## Frontend Development

Frontend docs: [frontend/README.md](./frontend/README.md).

## Deployment

FastAPI Cloud deployment: [deployment.md](./deployment.md).

Self-hosted deployment with Docker Compose: [deployment-docker-compose.md](./deployment-docker-compose.md).

## Development

General development docs: [development.md](./development.md).

This includes the local FastAPI and Vite workflow, Docker Compose services, `.env` configuration, and more.

## Release Notes

Check the file [release-notes.md](./release-notes.md).

## License

The Full Stack FastAPI Template is licensed under the terms of the MIT license.

## AdGuard AI: запуск

```bash
cp .env.example .env          # заменить все changethis (SECRET_KEY: python -c "import secrets; print(secrets.token_urlsafe(32))")
docker compose up -d --build  # db (pgvector), redis, minio, backend, celery-worker, celery-beat; миграции — сервис prestart
# сиды из crawler/seeds.txt
docker compose run --rm --no-deps -v ./crawler:/app/crawler:ro backend python -m app.scripts.load_seeds
# или через API: POST /api/v1/crawl/seeds {"channels": ["@name", ...]}
docker compose logs -f celery-worker
cd backend && uv run pytest tests/unit --noconftest
```

- API (нужен токен): `/api/v1/crawl/stats`, `/api/v1/crawl/observations?is_ad=true`, `/api/v1/crawl/frontier?status=probation`, `POST /api/v1/crawl/seeds`. Swagger: http://localhost:8000/docs
- MinIO: http://localhost:9001 (логин `MINIO_ACCESS_KEY` / `MINIO_SECRET_KEY`), бакет `evidence`. Adminer: http://localhost:8080
- Новая миграция: `cd backend && uv run alembic revision --autogenerate -m "..."` (нужен доступ к БД контейнера на 5432).

Переменные (`.env`): `REDIS_URL`, `MINIO_ENDPOINT`, `MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY`, `MINIO_BUCKET=evidence`,
`OLLAMA_URL=http://localhost:11434` (в контейнерах — `OLLAMA_URL_DOCKER`, по умолчанию `http://host.docker.internal:11434`), `OLLAMA_MODEL=gemma4:12b`,
`TG_MIN_INTERVAL_SEC=3` (минимальная пауза между запросами к t.me), `MAX_DISCOVERY_DEPTH=3`, `SCHEDULE_BATCH=50` (сколько каналов beat ставит в очередь раз в минуту).
