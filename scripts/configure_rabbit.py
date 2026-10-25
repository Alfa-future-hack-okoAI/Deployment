"""Идемпотентная настройка двух vhost, без секретов в журналах."""
import base64
import json
import os
import urllib.error
import urllib.request


def configure():
    auth = base64.b64encode(("okoai-admin:" + os.environ["RABBITMQ_ADMIN_PASSWORD"]).encode()).decode()
    def put(path, body):
        request = urllib.request.Request("http://rabbitmq:15672/api/" + path,
            data=json.dumps(body).encode(), method="PUT",
            headers={"Authorization": "Basic " + auth, "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                response.read()
        except urllib.error.HTTPError as error:
            raise RuntimeError(f"RabbitMQ setup failed: HTTP {error.code}") from None
    for vhost in ("account", "news"):
        put("vhosts/" + vhost, {})
    for user, password, vhosts in (
        ("account", "ACCOUNT_RABBIT_PASSWORD", ("account",)),
        ("news", "NEWS_RABBIT_PASSWORD", ("news",)),
        ("impact", "BI_RABBIT_PASSWORD", ("account", "news")),
        ("ml", "ML_RABBIT_PASSWORD", ("account", "news")),
    ):
        put("users/" + user, {"password": os.environ[password], "tags": ""})
        for vhost in vhosts:
            put(f"permissions/{vhost}/{user}", {"configure": ".*", "write": ".*", "read": ".*"})
    print("RabbitMQ: vhosts and application permissions configured")


if __name__ == "__main__":
    configure()
