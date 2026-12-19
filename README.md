<div align="center">
  <img src="extension/128.png" width="78" alt="纸间标志">
  <h1>纸间 PaperWeave</h1>
  <p><strong>为中英双语论文写作设计的本地工作台</strong></p>
  <p>对照修改两种语言，逐句审阅模型建议，把带修订的 Word 交给合作者。</p>
  <p><a href="https://github.com/panandicoding/PaperWeave/releases/latest"><strong>下载最新版本</strong></a> · <a href="docs/guide.md#版本对比与按段恢复">查看版本对比教程</a></p>
  <p>
    <a href="https://github.com/panandicoding/PaperWeave/releases"><img alt="Windows x64" src="https://img.shields.io/badge/Windows-x64-5650be"></a>
    <img alt="Python 3.10+" src="https://img.shields.io/badge/Python-3.10%2B-3572a5">
    <img alt="Chrome MV3" src="https://img.shields.io/badge/Chrome-MV3-167654">
    <a href="LICENSE"><img alt="AGPL v3 only" src="https://img.shields.io/badge/license-AGPL--3.0--only-433597"></a>
  </p>
  <p><a href="README.en.md">English</a> · <a href="docs/installation.md">安装与升级</a> · <a href="docs/guide.md">使用手册</a> · <a href="docs/extension.md">浏览器扩展</a> · <a href="CHANGELOG.md">更新日志</a></p>
</div>

![工作台中，左侧是论文大纲，中间逐段对照英文与中文，右侧是精修工具](docs/screenshots/workspace.png)

## 选择使用方式

| 你想做什么 | 从哪里开始 | 需要 Python 吗 |
| --- | --- | --- |
| Windows 日常写作 | 在 [Releases](https://github.com/panandicoding/PaperWeave/releases) 下载 `windows-x64.msi`，安装后从开始菜单打开 PaperWeave | 不需要 |
| 不安装，直接试用 | 下载 `windows-x64-portable.zip`，完整解压后运行 `PaperWeave.exe` | 不需要 |
| 阅读网页时做双语摘录 | 下载 `chrome.zip`，解压并[加载扩展](docs/extension.md) | 独立摘录不需要 |
| macOS、Linux 或参与开发 | 下载源码或克隆仓库，在虚拟环境里启动 | 3.10 及以上 |

Windows 桌面版会自动打开浏览器。**初次体验可以不配置模型**，直接打开内置示例，编辑一段文字，尝试快照或导出。翻译、改写、术语提取需要自行配置兼容 OpenAI Chat Completions 的服务，也可连接本机 Ollama。

## 从初稿到送审

1. **导入文稿**　支持带文本层的 PDF、DOCX、单文件 LaTeX、Markdown 和 TXT。用全文检索、章节导航和段落批注记录问题。
2. **保存版本**　在「修订 → 整篇快照」保存基线。回滚前自动备份当前稿，连同批注、术语表和写作偏好一起恢复。
3. **选择改写**　在精修面板生成建议，逐句勾选。切换到「改写后」查看合并结果。部分接受时再次检查引用、公式等受保护内容。
4. **核对并交稿**　检查数字、术语与引用标记。Word 导出可选原稿或任意快照作为基准，生成原生修订。也可导出干净稿、PDF、LaTeX、Markdown、TXT 和 JSON 归档。

| 逐句审阅 | 快照与回滚 |
| --- | --- |
| ![用模拟建议展示逐句选择](docs/screenshots/review.png) | ![保存版本](docs/screenshots/snapshots.png) |
| **投稿前核对** | **Word 修订导出** |
| ![校验数字和术语](docs/screenshots/qa.png) | ![选择 Word 对比基准](docs/screenshots/tracked.png) |

> 双向自动同步会以最后编辑的一侧为准，重译另一侧。需要独立保留两份人工稿时，请先在设置中关闭自动同步。模型生成的表述、数据和引用需要作者核实。

## 比较两版稿件

打开「修订 → 整篇快照」，点击一份快照旁的「对比」。例如，把样本量从 1,200 改成 1,250 后，可以用「数字变化」快速核对中英两侧。勾选需要找回的段落，即可恢复这几段的双语正文，其余段落、批注和术语保留。操作前会自动保存整篇快照。

![版本对比中高亮样本量的变化，支持逐段选择恢复](docs/screenshots/comparison.png)

「导出正文清单」会将当前筛选范围内的正文改动写入 TXT。清单不附批注和写作偏好，但包含旧文本，分享前请核对。

## 从源码启动

```bash
git clone https://github.com/panandicoding/PaperWeave.git
cd PaperWeave
python -m venv .venv
```

Windows PowerShell 可直接调用虚拟环境，无需更改执行策略。

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py
```

macOS 或 Linux 可用 `python3` 创建虚拟环境，然后运行以下命令。

```bash
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python app.py
```

默认打开 [127.0.0.1:5180](http://127.0.0.1:5180/)。端口占用、桌面版数据迁移、离线使用和 SSH 转发见[安装说明](docs/installation.md)。

## 数据与隐私

- 论文、快照和批注由本机 SQLite 保存，无需注册。桌面版与源码版的数据目录不同。
- 启用模型功能后，相关文本、上下文、术语和写作偏好会发给你配置的服务商。设置界面保存的密钥为本机明文，可改用环境变量。
- 修订稿包含被删除的文字，JSON 归档含批注和历史。投稿请检查分享范围。详见[安全政策](SECURITY.md)。
- 适合单人本机使用，未提供多用户鉴权。扫描 PDF 无 OCR，复杂排版与公式可能需要手工校对。

## 参与项目

先看[贡献指南](CONTRIBUTING.md)，再提交带最小复现步骤的 [Issue](https://github.com/panandicoding/PaperWeave/issues)。请用虚构数据演示问题。欢迎补充分句规则、领域术语和复杂文稿测试样例。

项目和扩展按 [GNU AGPL v3.0 only](LICENSE) 提供。依赖和构建说明见 [NOTICE](NOTICE) 和[发布指南](docs/releasing.md)。
