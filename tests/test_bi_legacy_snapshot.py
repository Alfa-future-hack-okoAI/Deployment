import asyncio
import json
import os
import unittest
from uuid import uuid4

from scripts.bi_legacy_snapshot import TABLES, downgrade, encode, legacy_payload, restore


RELEASE = "a" * 40
ARTICLE = {"title": "Тест", "modality": "decision", "parsed_by": "rules", "parse_note": "тест"}
CARD = {"consequences": [{"text": "Тест", "chain": [{"text": "звено"}]}], "ml_card": {"version": 2}}
ANALYSIS = {"articles": [ARTICLE], "cards": [CARD]}
PRESENTATION = {"items": [{"article": ARTICLE, "card": CARD, "display": {"notice": "сохранено"}}]}


class LegacyPayloadTests(unittest.TestCase):
    def test_removes_only_legacy_schema_incompatibilities(self):
        self.assertEqual(legacy_payload("analysis_results", encode(ANALYSIS)), {
            "articles": [{"title": "Тест"}],
            "cards": [{"consequences": [{"text": "Тест"}], "ml_card": {"version": 2}}],
        })
        item = legacy_payload("company_presentations", encode(PRESENTATION))["items"][0]
        self.assertEqual(item["display"], {"notice": "сохранено"})
        self.assertEqual(legacy_payload("company_presentations", encode({"items": [{"article": {}, "card": None}]})),
                         {"items": [{"article": {}, "card": None}]})

    @unittest.skipUnless(os.environ.get("BI_ROLLBACK_TEST_DSN"), "Requires an isolated PostgreSQL database")
    def test_archives_downgrades_and_restores_without_overwriting_new_edits(self):
        import asyncpg

        async def test():
            dsn = os.environ["BI_ROLLBACK_TEST_DSN"]
            if not dsn.rsplit("/", 1)[-1].endswith("_test"):
                self.fail("The test requires a dedicated *_test database")
            connection = await asyncpg.connect(dsn)
            try:
                async with connection.transaction():
                    await connection.execute("""
                        CREATE TABLE article_revisions (news_id uuid, revision int, payload jsonb, content_hash text);
                        CREATE TABLE card_revisions (card_id text, revision int, payload jsonb, content_hash text);
                        CREATE TABLE analysis_results (request_id uuid, payload jsonb, content_hash text);
                        CREATE TABLE company_presentations (request_id uuid, payload jsonb);
                    """)
                    identity = uuid4()
                    await connection.execute("INSERT INTO article_revisions VALUES ($1,1,$2,'article-hash')",
                                             identity, encode(ARTICLE))
                    await connection.execute("INSERT INTO card_revisions VALUES ('test',1,$1,'card-hash')", encode(CARD))
                    await connection.execute("INSERT INTO analysis_results VALUES ($1,$2,'analysis-hash')",
                                             identity, encode(ANALYSIS))
                    await connection.execute("INSERT INTO company_presentations VALUES ($1,$2)",
                                             identity, encode(PRESENTATION))
                    self.assertEqual(await downgrade(connection, RELEASE), dict.fromkeys(TABLES, 1))
                    self.assertEqual(await downgrade(connection, RELEASE), dict.fromkeys(TABLES, 0))
                    self.assertEqual(json.loads(await connection.fetchval("SELECT payload FROM article_revisions")),
                                     {"title": "Тест"})
                    self.assertTrue((await connection.fetchval("SELECT content_hash FROM article_revisions")).startswith("sha256:"))
                    newer = {"items": []}
                    await connection.execute("UPDATE company_presentations SET payload=$1", encode(newer))
                    self.assertEqual(await restore(connection, RELEASE), {"restored": 3, "rows_changed_after_rollback": 1})
                    self.assertEqual(json.loads(await connection.fetchval("SELECT payload FROM company_presentations")), newer)
                    self.assertEqual(json.loads(await connection.fetchval("SELECT payload FROM card_revisions")), CARD)
                    self.assertEqual(await connection.fetchval("SELECT content_hash FROM card_revisions"), "card-hash")
                    self.assertEqual(await connection.fetchval("SELECT count(*) FROM ml_final_rollback.bi_payloads"), 4)
            finally:
                await connection.close()

        asyncio.run(test())
