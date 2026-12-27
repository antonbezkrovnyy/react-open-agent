"""Bounded provider connectivity check without printing credentials."""

import os
import time

from dotenv import load_dotenv
from openai import OpenAI

load_dotenv("/root/mp-siem/agent.env")
client = OpenAI(
    base_url=os.environ["PARSER_AI_BASE_URL"],
    api_key=os.environ["PARSER_AI_API_KEY"],
    timeout=30,
    max_retries=0,
)
started = time.monotonic()
try:
    models = client.models.list()
    print({
        "ok": True,
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "model_count": len(models.data),
        "models": [model.id for model in models.data[:20]],
    })
except Exception as error:
    print({
        "ok": False,
        "elapsed_seconds": round(time.monotonic() - started, 3),
        "exception_type": type(error).__name__,
        "message": str(error)[:1000],
    })
