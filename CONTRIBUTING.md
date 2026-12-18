# 参与纸间

欢迎复现问题、补充解析测试或改进文档。先阅读[本地安装说明](docs/installation.md)和[安全政策](SECURITY.md)。所有示例请使用合成数据。

## 本地检查

在激活的虚拟环境中执行以下命令。集成测试使用临时数据目录和本机模拟模型，无需填写 API Key。

```bash
python -m pip install -r requirements.txt pytest playwright
python -m pytest -q
python -m playwright install chromium
python -m tests.browser_smoke
python -m tests.browser_extension
python tools/package_source.py
python tools/audit_release.py
```

Windows 已有 Edge 时，两个浏览器测试都可追加 `--channel msedge`。追加 `--screenshots` 可用内置示例重新生成文档图片。请逐张核对后再提交。

## 代码地图

| 文件 | 职责 |
| --- | --- |
| `app.py`、`db.py`、`coordinator.py` | 路由、SQLite、双向同步与取消 |
| `parsers.py`、`exporters.py`、`docx_revisions.py` | 文件格式、图表、Word 原生修订 |
| `engine.py`、`llm.py`、`settings.py` | 模型调用、提示和凭据边界 |
| `sentence_review.py`、`snapshots.py` | 句子对齐、部分接受、整篇回滚 |
| `static/`、`extension/` | 工作台和 Manifest V3 扩展 |
| `desktop.py`、`tools/` | Windows 启动器和发布构建 |

## Pull Request

- 每个 PR 聚焦一项变更，说明行为、验证方式和兼容性影响。涉及格式时请给出脱敏的最小样例。
- 新数据库字段应兼容现有数据和旧快照。模型写入须保留并发版本检查。新增扩展权限需解释用途并更新隐私说明。
- 新增发布文件时更新 `tools/package_source.py` 的清单。请勿提交本地数据、密钥、二进制构建物或真实论文。
- 提交的内容须有权按本项目 [AGPL-3.0-only](LICENSE) 许可分发。
