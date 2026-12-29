# 第三方代码与使用范围

本源码包用于学习、研究和技术交流。主项目尚未单独声明开源许可。若需再发布、改用其他许可或用于商业项目，请先向对应权利人确认授权范围。

## MediaCrawler

- 项目来源为 [NanmiCoder/MediaCrawler](https://github.com/NanmiCoder/MediaCrawler)，作者为 Relakkes。
- Copyright (c) [2024] [relakkes@gmail.com]
- 随包保留 [NON-COMMERCIAL LEARNING LICENSE 1.1 全文](crawler/MediaCrawler/LICENSE)。仅限非商业学习研究，保留原版权及许可声明，遵循原项目关于平台规则、访问范围和采集规模的要求。
- `crawler/MediaCrawler/` 为本地集成版本，供独立采集服务调用。平台适配和错误处理可能与上游不同。`sql/schema.sql` 中的八张表按该目录下的 `database/models.py` 生成。演示数据另外编写，均为虚构。
- 源码分享包不附带上游站点的部分文档素材、测试页面和浏览器会话。采集前请核实数据来源、使用权限和平台规则。

## 依赖与外部服务

Python 与前端第三方依赖分别列于各目录的 `pyproject.toml`、`package.json` 及对应锁文件中。模型权重、数据库镜像及 API 服务由使用者另行获取，并适用各自条款。使用外部服务前，请确认提交的研究主题和证据允许发送给所选服务商。
