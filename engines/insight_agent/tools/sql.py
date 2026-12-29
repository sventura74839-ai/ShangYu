"""抖音、微博、小红书、B站的帖子/评论共用的检索 SQL。"""
from sqlalchemy import text


def _count_sql(column: str) -> str:
    """将计数字段转换为数值，兼容空值、千分位和“1.2万”等展示格式。"""
    if column == "0":
        return "0"
    cleaned = (
        "TRIM(TRAILING '+' FROM "
        f"LOWER(REPLACE(TRIM(COALESCE({column}, '')), ',', '')))"
    )
    number = "[0-9]+([.][0-9]+)?"
    prefix = f"CAST(LEFT({cleaned}, CHAR_LENGTH({cleaned}) - 1) AS DECIMAL(24, 4))"
    return f"""CASE
        WHEN {cleaned} REGEXP '^{number}$'
            THEN CAST({cleaned} AS DECIMAL(24, 4))
        WHEN {cleaned} REGEXP '^{number}[万w]$' THEN {prefix} * 10000
        WHEN {cleaned} REGEXP '^{number}[千k]$' THEN {prefix} * 1000
        WHEN {cleaned} REGEXP '^{number}亿$' THEN {prefix} * 100000000
        ELSE 0
    END"""


def _published_at_sql(column: str) -> str:
    """毫秒时间戳归一为秒，并保持整数类型供 datetime.fromtimestamp 使用。"""
    return (
        f"CAST(CASE WHEN {column} >= 100000000000 "
        f"THEN FLOOR({column} / 1000) ELSE {column} END AS SIGNED)"
    )


def _source_sql(
    platform: str,
    table: str,
    content: str,
    published_at: str,
    *,
    likes: str,
    comments: str = "0",
    shares: str = "0",
    collects: str = "0",
    replies: str = "0",
) -> str:
    # 此处的表名、字段和表达式全部来自下面的固定配置，不接受用户输入。
    return f"""
        SELECT '{platform}' AS platform, '{table}' AS source_table,
            id AS mysql_primary_key,
            CONVERT(COALESCE({content}, '') USING utf8mb4)
                COLLATE utf8mb4_unicode_ci AS content,
            {_published_at_sql(published_at)} AS published_at,
            {_count_sql(likes)} AS eng_likes,
            {_count_sql(comments)} AS eng_comments,
            {_count_sql(shares)} AS eng_shares,
            {_count_sql(collects)} AS eng_collects,
            {_count_sql(replies)} AS eng_replies
        FROM {table}
    """


def _document_sql() -> str:
    """八张源表映射为同一组字段，供关键词检索和全量同步复用。"""
    # 小红书、B站同时保留标题和正文/简介，避免只能检索标题。
    title_and_body = (
        "CONCAT_WS(CHAR(10 USING utf8mb4), NULLIF(TRIM(title), ''), NULLIF(TRIM(`desc`), ''))"
    )
    sources = (
        _source_sql(
            "douyin", "douyin_aweme", "title", "create_time",
            likes="liked_count", comments="comment_count",
            shares="share_count", collects="collected_count",
        ),
        _source_sql(
            "douyin", "douyin_aweme_comment", "content", "create_time",
            likes="like_count", replies="sub_comment_count",
        ),
        _source_sql(
            "weibo", "weibo_note", "content", "create_time",
            likes="liked_count", comments="comments_count", shares="shared_count",
        ),
        _source_sql(
            "weibo", "weibo_note_comment", "content", "create_time",
            likes="comment_like_count", replies="sub_comment_count",
        ),
        _source_sql(
            "xhs", "xhs_note", title_and_body, "`time`",
            likes="liked_count", comments="comment_count",
            shares="share_count", collects="collected_count",
        ),
        _source_sql(
            "xhs", "xhs_note_comment", "content", "create_time",
            likes="like_count", replies="sub_comment_count",
        ),
        _source_sql(
            "bilibili", "bilibili_video", title_and_body, "create_time",
            likes="liked_count", comments="video_comment",
            shares="video_share_count", collects="video_favorite_count",
        ),
        _source_sql(
            "bilibili", "bilibili_video_comment", "content", "create_time",
            likes="like_count", replies="sub_comment_count",
        ),
    )
    union_sql = "\nUNION ALL\n".join(sources)
    return f"""
        SELECT platform, source_table, mysql_primary_key, content, published_at,
            eng_likes, eng_comments, eng_shares, eng_collects, eng_replies,
            CASE WHEN source_table IN (
                'douyin_aweme_comment', 'weibo_note_comment',
                'xhs_note_comment', 'bilibili_video_comment'
            ) THEN eng_likes + eng_replies * 3
            ELSE eng_likes + eng_comments * 4 + eng_shares * 5 + eng_collects * 2
            END AS hotness_score
        FROM ({union_sql}) AS normalized_documents
    """


def db_sql_statement():
    """在线关键词召回：绑定查询值，统一排序并限制八张表合计返回条数。"""
    return text(f"""
        SELECT platform, source_table, mysql_primary_key,
            content AS title_or_content, published_at,
            eng_likes, eng_comments, eng_shares, eng_collects, eng_replies,
            hotness_score
        FROM ({_document_sql()}) AS db_call_candidates
        WHERE content LIKE :search_term
        ORDER BY hotness_score DESC, published_at DESC
        LIMIT :limit
    """)


def vector_sql_statement():
    """离线同步全量读取八张源表，不附加关键词过滤和数量限制。"""
    return text(_document_sql())
