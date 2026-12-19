# 安装、运行与升级

[返回首页](../README.md) · [Chrome 扩展](extension.md) · [模型与使用手册](guide.md)

## Windows 10 / 11 x64

1. 打开 [GitHub Releases](https://github.com/panandicoding/PaperWeave/releases)，在同一个版本的 Assets 中选安装包或免安装包，并下载 `SHA256SUMS.txt`。若从本地收到构建产物，可以直接使用相应文件。
2. 在下载目录打开 PowerShell，运行 `Get-FileHash .\PaperWeave-1.7.0-windows-x64.msi -Algorithm SHA256`，换成实际文件名并比对校验值。校验值可检查下载完整性。当前包未做 Windows 代码签名，如有未知来源警告，请先核实来源或改用源码，切勿关闭系统安全保护。
3. **安装版**　双击 MSI，完成后在开始菜单搜索 `PaperWeave`。程序安装在当前用户的 `%LOCALAPPDATA%\Programs\PaperWeave`。通过 Windows「已安装的应用」卸载。
4. **免安装版**　将 ZIP 完整解压到普通文件夹。进入 PaperWeave 文件夹，双击 `PaperWeave.exe`。程序依赖同级 `_internal` 目录，不能只复制 EXE。退出后可移除程序文件夹。
5. 窗口显示本机地址并打开默认浏览器。使用时将窗口最小化即可。浏览器关闭后可点「打开工作台」重开。退出前等稿件保存完毕，再关闭纸间窗口。

两种桌面版共用 `%LOCALAPPDATA%\PaperWeave\data`，与程序目录分离。点击「数据目录」可以定位。卸载保留稿件和设置。请勿同时用两个服务写同一数据库。端口从 5180 起自动查找，最高 5199，扩展应使用窗口中实际显示的端口。

## 源码版与本机部署

使用 64 位 Python 3.10 或更高版本，推荐 3.12。下载并解压源码，进入包含 `app.py` 的目录。首次安装需要连接 Python 包索引。

```powershell
# Windows PowerShell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app.py --port 5180
```

没有 `py` 时可将第一行的 `py -3.12` 替换成 `python`。之后也可以双击 `启动纸间.bat`，脚本会优先使用已创建的虚拟环境。

```bash
# macOS / Linux
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python app.py --port 5180 --no-browser
```

打开 [本机工作台](http://127.0.0.1:5180/)，停止时按 Ctrl+C。端口被占用时换成 5181 等空闲端口，并相应调整浏览器地址。运行时无需 Node.js。

### 可选的远程个人环境

应用仅接受回环地址，适合单人使用。不要把它作为公共网站部署，也不要直接开放端口。在可信、仅本人可访问的开发机上以前述 `--no-browser` 命令启动，再从本地建立 SSH 隧道。

```bash
ssh -N -L 127.0.0.1:5182:127.0.0.1:5180 user@your-host
```

在本机打开 `http://127.0.0.1:5182/`。这种方式下，稿件和设置存在远端主机，模型服务也由该主机连接。避免在多人共用主机上运行。

### 配置与离线模式

| 变量 | 用途 |
| --- | --- |
| `PAPERWEAVE_DATA` | 数据目录的绝对路径，建议放在仓库外 |
| `PAPERWEAVE_PORT` | 源码版端口，默认 5180 |
| `PAPERWEAVE_NO_SEED=1` | 新库不创建内置示例 |
| `PAPERWEAVE_BASE_URL`、`PAPERWEAVE_MODEL`、`PAPERWEAVE_API_KEY` | 初次配置兼容模型服务，密钥与该地址绑定 |
| `OPENAI_API_KEY`、`DEEPSEEK_API_KEY` 等 | 对应官方预设的密钥，完整说明见[手册](guide.md) |

已有设置优先。服务商切换时，清除原密钥或为新地址重新填写密钥。自定义服务的密钥请与其地址一起配置，勿放入 URL。远程服务要求 HTTPS，本机 Ollama 可用 `http://localhost:11434/v1`。安装完成后不配置模型即可离线编辑。需要离线翻译时须先在本机准备可用模型，选择本机服务。OpenCode Go 的模型目录刷新会联网。

## 升级、备份与迁移

1. 停止原服务，确保其他窗口不再写入。完整备份当前数据目录，包括数据库及其伴随文件、`uploads`、`settings.json`。后者含明文密钥，迁移到其他机器时建议重新配置。
2. 桌面版升级可安装更高版本 MSI，或在新目录解压免安装包。源码版请保留原 `data/`，更新代码和依赖后启动。首次启动会自动建立缺少的表。
3. 从源码版迁往桌面版时，可在启动前将 `PAPERWEAVE_DATA` 指向现有数据目录，或将完整备份复制到**空的**桌面数据目录。不要用一个库直接覆盖另一个库。
4. 验证稿件、插图和快照。整篇快照随论文删除，JSON 仅供归档，无法替代完整目录备份。

## 排查

- 没有自动打开浏览器时复制启动窗口中的地址。无法连接时检查窗口是否还在、端口是否一致。
- 升级后仍是旧界面时保存正文、重启服务，再按 Ctrl+F5。可访问 `/api/health` 查看版本。
- 看不到旧稿件时检查数据目录，尤其是从源码版切换到桌面版时。切换端口后浏览器星标和阅读位置也可能不同。
- Windows 受组织策略限制而拒绝安装时，请联系管理员或使用允许的源码运行方式。
