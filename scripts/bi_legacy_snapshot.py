"""Archive fields a pre-final BI image cannot validate, then project its legacy schema."""

import argparse
import asyncio
import hashlib
import json
import os
import re
from urllib.parse import urlsplit, urlunsplit


ARTICLE_FIELDS = ("modality", "parsed_by", "parse_note")
CLAIM_BLOCKS = ("what_happened", "why_important", "consequences", "actions", "bank_view", "hypotheses")
TABLES = {
    "article_revisions": ("news_id", "revision"),
    "card_revisions": ("card_id", "revision"),
    "analysis_results": ("request_id",),
    "company_presentations": ("request_id",),
}
ARCHIVE = "ml_final_rollback.bi_payloads"


def project_article(article):
    for key in ARTICLE_FIELDS:
        article.pop(key, None)


def project_card(card):
    for block in CLAIM_BLOCKS:
        for claim in card.get(block, []):
            claim.pop("chain", None)


def legacy_payload(table, raw):
    payload = json.loads(raw)
    if table == "article_revisions":
        project_article(payload)
    elif table == "card_revisions":
        project_card(payload)
    elif table == "analysis_results":
        for article in payload.get("articles", []):
            project_article(article)
        for card in payload.get("cards", []):
            project_card(card)
    else:
        for item in payload.get("items", []):
            project_article(item["article"])
            if item.get("card") is not None:
                project_card(item["card"])
    return payload


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def payload_hash(table, payload):
    if table == "company_presentations":
        return None
    if table == "analysis_results":
        payload = {key: value for key, value in payload.items() if key not in {"event_id", "occurred_at"}}
    return "sha256:" + hashlib.sha256(encode(payload).encode()).hexdigest()


async def update(connection, table, row_key, replacement, content_hash, expected):
    columns = TABLES[table]
    predicates = " AND ".join(f"{column}::text = ${index}" for index, column in enumerate(columns, 4))
    params = [replacement, content_hash, expected, *row_key]
    set_hash = "" if table == "company_presentations" else ", content_hash = $2"
    expected_type = " AND ($2::text IS NULL)" if table == "company_presentations" else ""
    return await connection.execute(
        f"UPDATE public.{table} SET payload = $1::jsonb{set_hash} "
        f"WHERE payload = $3::jsonb AND {predicates}{expected_type}", *params,
    )


async def downgrade(connection, release):
    await connection.execute("CREATE SCHEMA IF NOT EXISTS ml_final_rollback")
    await connection.execute("REVOKE ALL ON SCHEMA ml_final_rollback FROM PUBLIC")
    await connection.execute(f"""
        CREATE TABLE IF NOT EXISTS {ARCHIVE} (
            release text NOT NULL, table_name text NOT NULL, row_key jsonb NOT NULL,
            original_payload jsonb NOT NULL, original_hash text,
            legacy_payload jsonb NOT NULL,
            PRIMARY KEY (release, table_name, row_key)
        )""")
    migrated = {}
    for table, columns in TABLES.items():
        select_key = ", ".join(f"{column}::text AS {column}" for column in columns)
        select_hash = "NULL::text" if table == "company_presentations" else "content_hash"
        migrated[table] = 0
        # The BI writers are stopped. Process a cursor in one transaction so
        # readers can never see a partial projection and an error rolls back every change.
        async for row in connection.cursor(
            f"SELECT {select_key}, payload, {select_hash} AS digest FROM public.{table}", prefetch=32,
        ):
            before = json.loads(row["payload"])
            after = legacy_payload(table, row["payload"])
            if before == after:
                continue
            row_key = [row[column] for column in columns]
            replacement = encode(after)
            await connection.execute(
                f"INSERT INTO {ARCHIVE} VALUES ($1, $2, $3::jsonb, $4::jsonb, $5, $6::jsonb)",
                release, table, encode(row_key), row["payload"], row["digest"], replacement,
            )
            changed = await update(connection, table, row_key, replacement, payload_hash(table, after), row["payload"])
            if changed != "UPDATE 1":
                raise RuntimeError("A BI row changed during the rollback")
            migrated[table] += 1
    return migrated


async def restore(connection, release):
    restored = skipped = 0
    async for row in connection.cursor(
        f"SELECT table_name, row_key, original_payload, original_hash, legacy_payload FROM {ARCHIVE} WHERE release = $1",
        release, prefetch=32,
    ):
        if row["table_name"] not in TABLES:
            raise RuntimeError("Unexpected table in the BI rollback archive")
        changed = await update(
            connection, row["table_name"], json.loads(row["row_key"]), row["original_payload"], row["original_hash"],
            row["legacy_payload"],
        )
        if changed == "UPDATE 1":
            restored += 1
        else:
            skipped += 1
    return {"restored": restored, "rows_changed_after_rollback": skipped}


async def run(mode, release):
    import asyncpg

    url = urlsplit(os.environ["DB_URL"])
    if url.scheme != "postgresql+asyncpg":
        raise ValueError("Expected BI PostgreSQL DSN")
    dsn = urlunsplit(url._replace(scheme="postgresql"))
    connection = await asyncpg.connect(dsn, timeout=12)
    try:
        async with connection.transaction():
            await connection.execute("SET LOCAL lock_timeout = '8s'")
            await connection.execute("SELECT pg_advisory_xact_lock(46201463)")
            summary = await (downgrade if mode == "downgrade" else restore)(connection, release)
    finally:
        await connection.close()
    print(f"BI {mode} ({release}): {summary}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("downgrade", "restore"))
    parser.add_argument("release")
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", args.release):
        parser.error("release must be a deployment SHA")
    asyncio.run(run(args.mode, args.release))
