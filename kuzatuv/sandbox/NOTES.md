# sandbox — эксплуатация

Основные заметки зоны: `kuzatuv/synthetic_sandbox/NOTES.md`; HTTP-контракт: `sandbox/README.md`.

* `docker-compose.yml` не менялся и подходит как есть: `build: ./sandbox`, только `expose: 8100`, сеть `sandbox`
  (без `postgres`), healthcheck `python -c "urllib…/health"` — в образе есть `python`.
* Желательно (integration): `init: true` у сервиса `sandbox` (Chromium порождает дочерние процессы).
* Песочница ходит в интернет только для реальных лендингов из постов (`SANDBOX_ALLOW_EXTERNAL=1`);
  для полностью офлайн-демо можно задать `SANDBOX_ALLOW_EXTERNAL=0` — синтетика `*.example` отдаётся локально.
* После правки генератора синтетики пересобрать образ: `docker compose build sandbox`.
