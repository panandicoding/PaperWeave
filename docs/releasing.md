# 构建与发布

发布前请在干净的源码检出目录操作，不要将运行中的数据目录加入版本控制。手动修改 `app.py` 和 `extension/manifest.json` 的版本号并更新 CHANGELOG。所有构建工具均从仓库根目录运行。

## 源码和扩展

```bash
python tools/package_source.py
python tools/audit_release.py
```

打包器使用明确清单，只把指定源文件、测试、许可和演示截图放入源码 ZIP。扩展包的 `manifest.json` 在根目录。校验脚本检查清单相符、路径、版本、权限和部分高风险凭据特征。还应将源码 ZIP 解压至新目录，对该目录运行 `gitleaks dir --redact --no-banner .`，并人工核对截图和文案。

## Windows x64

使用独立的 64 位 CPython 3.12 构建环境。MSI 制作使用该版本的标准库 msilib。构建所需依赖版本记录在 `tools/windows.lock`，不适用于其他平台。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --only-binary=:all: -r tools/windows.lock pytest
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe tools/package_source.py
.\.venv\Scripts\python.exe tools/build_windows.py
.\.venv\Scripts\python.exe tools/audit_release.py --windows
```

构建器用 PyInstaller 生成目录式应用，并在临时库中验证内置示例、静态资源、Word 和 PDF 导出。打包器再制作免安装 ZIP 与当前用户 MSI。请在干净 Windows 测试机验证安装、开始菜单入口、启动、卸载和保留数据。未签名包不能声称已通过代码签名验证。

## 发布检查

发布工作流会先在临时 Windows 环境中安装 MSI，验证开始菜单快捷方式、示例稿、Word 修订与 PDF 导出，再卸载并检查模拟数据文件是否保留。若该标签已有公开版本，会保留已有附件和说明。通过网页手动发布后，可在 Actions 中运行 **Verify published installer**，从本仓库下载最新正式版 MSI、比对校验表并在全新的临时机器上复测。只在 GitHub 托管的 Windows 测试机上执行安装测试脚本。校验表不能替代代码签名。

- 清单变更与依赖升级需人工审查。扫描源码、最终文件和 Git 历史，核对 Windows 包的许可证目录。检查 `SHA256SUMS.txt` 是否列出全部四个发布文件。
- 按 AGPL-3.0-only 提供对应源码与构建说明，保持 Windows 二进制、源码和许可证同时可获取。第三方代码按各自许可提供，保留通知。当前 PDF 解析使用 [PyMuPDF 1.28.2 的发布源码](https://pypi.org/project/PyMuPDF/1.28.2/#files)及 [MuPDF](https://github.com/ArtifexSoftware/mupdf)。分发前复核对应源代码可获取性和第三方许可义务。
- 从通过检查的提交打 `vX.Y.Z` 标签。发布工作流核对标签和版本，执行测试、重新制作四个包与校验文件，最后调用 GitHub CLI 发布。工作流仅在标签上具有写入权限。请确认仓库 Actions 可用，检查运行结果和 Release 下载链接。
- 扩展商店提交是独立流程，需要开发者账号、隐私声明、实机截图和审核。仅发布 ZIP 不会自动上架。
