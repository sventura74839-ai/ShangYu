"""MySQL 回归测试：临时表覆盖源表，仅在当前连接内使用，不改动真实数据。

运行前设置 INSIGHT_MYSQL_TESTS=1，使用项目 .env 中的 MySQL 连接配置。
"""
import os
import unittest
from datetime import datetime

from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

from engines.contracts.settings import get_settings
from engines.insight_agent.repositories.db_repository import DataBaseSearchRepository
from engines.insight_agent.repositories.sync.reader import DocumentRecordReader
from engines.insight_agent.tools.sql import db_sql_statement, vector_sql_statement


@unittest.skipUnless(os.environ.get("INSIGHT_MYSQL_TESTS") == "1", "需要启用 MySQL 临时表测试")
class InsightSourceSqlTests(unittest.TestCase):
    def setUp(self):
        settings = get_settings()
        engine = create_engine(URL.create(
            "mysql+pymysql", username=settings.DB_USER,
            password=settings.DB_PASSWORD, host=settings.DB_HOST,
            port=settings.DB_PORT, database=settings.DB_NAME,
            query={"charset": "utf8mb4"},
        ))
        self.addCleanup(engine.dispose)
        self.connection = engine.connect()
        self.addCleanup(self.connection.close)
        schemas = {
            "douyin_aweme": "title TEXT, create_time BIGINT, liked_count TEXT, comment_count TEXT, share_count TEXT, collected_count TEXT",
            "douyin_aweme_comment": "content TEXT, create_time BIGINT, like_count TEXT, sub_comment_count TEXT",
            "weibo_note": "content TEXT, create_time BIGINT, liked_count TEXT, comments_count TEXT, shared_count TEXT",
            "weibo_note_comment": "content TEXT, create_time BIGINT, comment_like_count TEXT, sub_comment_count TEXT",
            "xhs_note": "title TEXT, `desc` TEXT, `time` BIGINT, liked_count TEXT, comment_count TEXT, share_count TEXT, collected_count TEXT",
            "xhs_note_comment": "content TEXT, create_time BIGINT, like_count TEXT, sub_comment_count TEXT",
            "bilibili_video": "title TEXT, `desc` TEXT, create_time BIGINT, liked_count TEXT, video_comment TEXT, video_share_count TEXT, video_favorite_count TEXT",
            "bilibili_video_comment": "content TEXT, create_time BIGINT, like_count TEXT, sub_comment_count TEXT",
        }
        for table, columns in schemas.items():
            collation = "utf8mb4_unicode_ci" if table.startswith(("xhs", "bilibili")) else "utf8mb4_general_ci"
            self.connection.exec_driver_sql(
                f"CREATE TEMPORARY TABLE `{table}` (id INT PRIMARY KEY, {columns}) "
                f"CHARACTER SET utf8mb4 COLLATE {collation}"
            )
        self.insert("douyin_aweme", title="抖音标题", create_time=1750000000,
                    liked_count="10", comment_count="2", share_count="3", collected_count="4")
        self.insert("douyin_aweme_comment", content="抖音评论", create_time=1750000000,
                    like_count="2", sub_comment_count="3")
        self.insert("weibo_note", content="微博正文", create_time=1750000000,
                    liked_count="10", comments_count="2", shared_count="3")
        self.insert("weibo_note_comment", content="微博评论", create_time=1750000000,
                    comment_like_count="2", sub_comment_count="3")
        self.insert("xhs_note", title="小红书标题", desc="正文独有词",
                    time=1750000000123, liked_count="1.2万", comment_count="3",
                    share_count="2", collected_count="4")
        self.insert("xhs_note_comment", content="小红书评论", create_time=1750000000456,
                    like_count="5", sub_comment_count="2")
        self.insert("bilibili_video", title="B站标题", desc="简介独有词",
                    create_time=1750000001, liked_count="1,234", video_comment="2",
                    video_share_count="3", video_favorite_count="4")
        self.insert("bilibili_video_comment", content="B站评论", create_time=1750000001,
                    like_count="", sub_comment_count=None)

    def insert(self, table, **values):
        values.setdefault("id", 1)
        columns = ", ".join(f"`{column}`" for column in values)
        placeholders = ", ".join(f":{column}" for column in values)
        self.connection.execute(text(
            f"INSERT INTO `{table}` ({columns}) VALUES ({placeholders})"
        ), values)

    def all_rows(self):
        return self.connection.execute(vector_sql_statement()).mappings().all()

    def search(self, keyword, limit=100):
        return self.connection.execute(db_sql_statement(), {
            "search_term": f"%{keyword}%", "limit": limit,
        }).mappings().all()

    def test_all_eight_sources_map_to_the_same_document_contract(self):
        rows = self.all_rows()
        self.assertEqual(len(rows), 8)
        self.assertEqual({row["platform"] for row in rows}, {"douyin", "weibo", "xhs", "bilibili"})
        reader = DocumentRecordReader()
        documents = [reader._map_row_to_document(row) for row in rows]
        self.assertEqual(len({doc.doc_id for doc in documents}), 8)
        for row in rows:
            self.assertIsInstance(row["published_at"], int)
            self.assertEqual(set(row), {
                "platform", "source_table", "mysql_primary_key", "content", "published_at",
                "eng_likes", "eng_comments", "eng_shares", "eng_collects", "eng_replies", "hotness_score",
            })

    def test_keyword_and_full_read_cover_the_same_sources(self):
        reader = DocumentRecordReader()
        repository = DataBaseSearchRepository()
        offline_ids = {reader._map_row_to_document(row).doc_id for row in self.all_rows()}
        online_ids = {repository._map_row_to_document(row).doc_id for row in self.search("")}
        self.assertEqual(online_ids, offline_ids)

    def test_title_body_and_comments_are_all_searchable(self):
        for keyword, expected in (
            ("小红书标题", "xhs_note"), ("正文独有词", "xhs_note"),
            ("小红书评论", "xhs_note_comment"), ("B站标题", "bilibili_video"),
            ("简介独有词", "bilibili_video"), ("B站评论", "bilibili_video_comment"),
        ):
            with self.subTest(keyword=keyword):
                self.assertEqual([row["source_table"] for row in self.search(keyword)], [expected])

    def test_millisecond_timestamps_and_hotness_are_normalized(self):
        by_table = {row["source_table"]: row for row in self.all_rows()}
        self.assertEqual(by_table["xhs_note"]["published_at"], 1750000000)
        self.assertEqual(by_table["xhs_note_comment"]["published_at"], 1750000000)
        self.assertEqual(by_table["bilibili_video"]["published_at"], 1750000001)
        expected_scores = {
            "douyin_aweme": 41, "douyin_aweme_comment": 11,
            "weibo_note": 33, "weibo_note_comment": 11,
            "xhs_note": 12030, "xhs_note_comment": 11,
            "bilibili_video": 1265, "bilibili_video_comment": 0,
        }
        for table, expected in expected_scores.items():
            self.assertEqual(float(by_table[table]["hotness_score"]), expected)
        document = DocumentRecordReader()._map_row_to_document(by_table["xhs_note"])
        self.assertEqual(document.published_at, datetime.fromtimestamp(1750000000))
        self.assertEqual(document.engagement["likes"], 12000.0)

    def test_limit_applies_after_global_hotness_sorting(self):
        self.assertEqual(
            [row["source_table"] for row in self.search("", limit=2)],
            ["xhs_note", "bilibili_video"],
        )

    def test_equal_hotness_is_sorted_by_normalized_publish_time(self):
        self.insert("xhs_note", id=2, title="同分词", desc=None, time=1750000000999)
        self.insert("bilibili_video", id=2, title="同分词", desc=None, create_time=1750000050)
        rows = self.search("同分词", limit=1)
        self.assertEqual(rows[0]["source_table"], "bilibili_video")

    def test_missing_title_and_metrics_do_not_break_mapping(self):
        self.insert("xhs_note", id=2, title=None, desc="只有正文",
                    time=1750000000000, liked_count=None, comment_count="",
                    share_count=None, collected_count="")
        row = self.search("只有正文")[0]
        document = DataBaseSearchRepository()._map_row_to_document(row)
        self.assertEqual(document.content, "只有正文")
        self.assertEqual(document.hotness_score, 0.0)
        self.assertTrue(all(value == 0.0 for value in document.engagement.values()))

    def test_display_counts_are_converted_before_ranking(self):
        for identifier, (value, expected) in enumerate((
            ("2.5万", 25000), ("1.2w", 12000), ("2k", 2000), ("2千", 2000),
            ("1亿", 100000000), ("1,234", 1234), ("42+", 42),
            ("", 0), (None, 0), ("不可用", 0),
        ), start=2):
            self.insert("xhs_note", id=identifier, title=f"计数测试{identifier}",
                        time=1750000000000, liked_count=value)
            row = next(row for row in self.search(f"计数测试{identifier}")
                       if row["mysql_primary_key"] == identifier)
            self.assertEqual(float(row["eng_likes"]), expected)
            self.assertEqual(float(row["hotness_score"]), expected)

    def test_keyword_is_bound_as_data(self):
        self.assertEqual(self.search("%' OR 1=1 --"), [])
        self.insert("xhs_note", id=2, title="单引号'关键词", time=1750000000000)
        self.assertEqual(len(self.search("单引号'关键词")), 1)

    def test_mixed_collations_and_emoji_are_supported(self):
        self.insert("weibo_note", id=2, content="跨表🙂关键词", create_time=1750000000)
        self.insert("bilibili_video", id=2, title="跨表🙂关键词", create_time=1750000000)
        rows = self.search("跨表🙂")
        self.assertEqual({row["source_table"] for row in rows}, {"weibo_note", "bilibili_video"})
        self.assertTrue(all("🙂" in row["title_or_content"] for row in rows))


if __name__ == "__main__":
    unittest.main()
