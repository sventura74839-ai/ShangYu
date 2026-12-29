-- 仅在空演示库导入。所有帖子、评论及互动量均为虚构，主题为“图书馆延时开放”。
-- 每张表插入一条，固定主键可避免误重复导入。请勿在生产库运行。
SET NAMES utf8mb4;
SET @t = UNIX_TIMESTAMP() - 86400;
START TRANSACTION;
INSERT INTO douyin_aweme (id, aweme_id, title, create_time, liked_count, comment_count, share_count, collected_count)
VALUES (1, 101, '【模拟】图书馆延时开放首周，东馆试行闭馆时间从20点延至22点。', @t, '120', '18', '9', '6');
INSERT INTO douyin_aweme_comment (id, comment_id, aweme_id, content, create_time, like_count, sub_comment_count)
VALUES (1, 102, 101, '【模拟】图书馆延时开放后，下班也有时间借书，希望周末也保留。', @t+600, '31', '3');
INSERT INTO weibo_note (id, note_id, content, create_time, liked_count, comments_count, shared_count)
VALUES (1, 201, '【模拟】图书馆延时开放仅在东馆试行两周，西馆暂时维持原有安排。', @t+1200, '87', '22', '12');
INSERT INTO weibo_note_comment (id, comment_id, note_id, content, create_time, comment_like_count, sub_comment_count)
VALUES (1, 202, 201, '【模拟】图书馆延时开放的公告没有说明自习座位是否需要预约。', @t+1800, '14', '2');
INSERT INTO xhs_note (id, note_id, title, `desc`, `time`, liked_count, comment_count, share_count, collected_count)
VALUES (1, 'demo-301', '【模拟】图书馆延时开放体验', '晚八点到东馆仍能借阅，自习区较满。', @t+2400, '92', '8', '7', '26');
INSERT INTO xhs_note_comment (id, comment_id, note_id, content, create_time, like_count, sub_comment_count)
VALUES (1, 'demo-302', 'demo-301', '【模拟】图书馆延时开放让我能错峰学习，但夜间公交班次偏少。', @t+3000, '19', 2);
INSERT INTO bilibili_video (id, video_id, video_url, title, `desc`, create_time, liked_count, video_comment, video_share_count, video_favorite_count)
VALUES (1, 401, 'https://example.org/demo/401', '【模拟】图书馆延时开放观察', '视频记录东馆试行晚间服务，未统计全市到馆人数。', @t+3600, 63, '11', '5', '8');
INSERT INTO bilibili_video_comment (id, comment_id, video_id, content, create_time, like_count, sub_comment_count)
VALUES (1, 402, 401, '【模拟】希望图书馆延时开放试点结束后公布到馆人数和人力成本。', @t+4200, '17', '1');
COMMIT;
