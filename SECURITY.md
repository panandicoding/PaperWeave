# 安全政策 · Security

## 报告漏洞

请通过 [GitHub 私密漏洞报告](https://github.com/panandicoding/PaperWeave/security/advisories/new) 联系维护者。若仓库尚未启用此入口，可在 Issues 中仅请求私密联系渠道，请勿公开复现细节、密钥、原稿、真实截图或导出文件。优先维护最新稳定版本。请提供版本、操作系统、影响范围和使用虚构数据的复现步骤。

Report privately via [GitHub Security Advisories](https://github.com/panandicoding/PaperWeave/security/advisories/new). If unavailable, request a private contact channel without disclosing the issue. Use synthetic examples only. Security fixes target the latest stable release.

## 适用范围

- 纸间面向可信的单用户电脑。接口没有账号或密码。服务仅绑定回环地址，并检查请求 Host、浏览器来源和 Fetch Metadata。本机其他程序仍可能读取本地接口或文件。不要开放公网端口，也不要与不可信用户共用运行环境。
- 模型调用将正文、上下文、术语、偏好等发送给所选服务。自动翻译可在设置中关闭。仅连接可信服务。远程地址要求 HTTPS，禁止 URL 内嵌凭据和查询参数。更换地址不会自动复用旧地址的密钥。服务端错误正文不直接转发给页面。
- 在设置中手动输入的密钥会明文保存在 `settings.json`。可使用环境变量避免另存到磁盘。请保护账号、系统备份与云同步目录。疑似泄露时先在服务商处撤销密钥，再替换配置并检查使用记录。
- 数据目录含未发表稿件、原文件、历史版本、批注及快照。请先关闭服务再备份整个目录。JSON 归档含历史与批注，Word 修订稿含删除文字。向外发送前务必检查元数据和文件内容。
- 扩展仅在主动读取时获取选区。送入工作台时由指定的本机标签页一次性领取摘录。不要将端口改成其他程序的端口。详见[扩展隐私说明](docs/extension.md)。
- 文件解析依赖本地软件库。请及时更新依赖，仅打开可信文件。不要将生产数据交给测试或截图流程。

## 发布前

使用 `python tools/package_source.py` 生成白名单源码包，并在干净目录检查内容。用 `python tools/audit_release.py` 检查待发布文件，另外运行 Gitleaks。不要上传工作目录、调试日志或浏览器配置文件。秘密扫描无法识别所有私有内容，截图也需要人工复核。
