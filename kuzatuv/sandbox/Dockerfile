# Браузерная песочница Kuzatuv (этап M8, раздел 7.5 ТЗ): Playwright + Chromium, HTTP API на 8100.
# Образ содержит синтетические лендинги (landings/, генерирует data/synthetic/make_synthetic.py);
# хосты *.example отдаются браузеру из этого каталога через перехват запросов Playwright.
FROM mcr.microsoft.com/playwright/python:v1.55.0-noble

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    SANDBOX_LANDINGS_DIR=/srv/landings \
    SANDBOX_HARD_TIMEOUT=30

WORKDIR /srv
COPY requirements.txt ./
RUN python -m pip install -r requirements.txt || python -m pip install --break-system-packages -r requirements.txt

COPY sandbox_service ./sandbox_service
COPY landings ./landings

# Непривилегированный пользователь образа Playwright; файлы песочницы только для чтения.
USER pwuser
EXPOSE 8100
CMD ["python", "-m", "sandbox_service"]
