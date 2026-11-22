"""Проверка HTTP и потребителей ML после запуска, без вызовов LLM."""
import asyncio
import json
import os
import sys
import urllib.request

import aio_pika


async def check():
    with urllib.request.urlopen("http://127.0.0.1:8090/health", timeout=8) as response:
        health = json.load(response)
    if health["status"] != "ok":
        raise RuntimeError("HTTP is not ready")
    for env, queue in (("RABBITMQ_URL", "news.collected"),
                       ("ACCOUNT_RABBITMQ_URL", "ml-service.company-ai-preparations"),
                       ("ACCOUNT_RABBITMQ_URL", "ml-service.daily-ai-preparations")):
        connection = await aio_pika.connect(os.environ[env], timeout=10)
        async with connection:
            channel = await connection.channel()
            queue_obj = await channel.declare_queue(queue, passive=True)
            if queue_obj.declaration_result.consumer_count < 1:
                raise RuntimeError("ML consumer is not ready")
    print("ML HTTP and RabbitMQ consumers ready; LLM mode: " + health["llm_mode"])


if __name__ == "__main__":
    for attempt in range(12):
        try:
            asyncio.run(check())
            break
        except Exception as error:
            if attempt == 11:
                print("ML readiness failed: " + type(error).__name__, file=sys.stderr)
                raise SystemExit(1)
            import time
            time.sleep(5)
