"""smart_search (раздел 7.2 ТЗ): находит всю кампанию по одной рекламе — PDQ + CLIP + MinHash, группы креативов.

Сам не краулит: картинки берёт из BlobStore (их сохранил collector), посты — через ``collector.service``,
признаки — через ``inference.service``. Публичный вход для соседей — только ``service.py``.
"""
