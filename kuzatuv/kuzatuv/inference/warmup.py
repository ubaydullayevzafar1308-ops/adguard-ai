"""Совместимость с текущим Dockerfile (``python -m kuzatuv.inference.warmup``): то же, что ``download_weights``."""

from __future__ import annotations

import sys

from .download_weights import main

if __name__ == "__main__":
    sys.exit(main())
