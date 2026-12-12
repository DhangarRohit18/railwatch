"""ASGI entrypoint for uvicorn (`uvicorn app.main:app`)."""

from app.factory import create_app

app = create_app()
