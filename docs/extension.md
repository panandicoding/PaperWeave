# Chrome 双语摘录扩展

<img src="screenshots/extension.png" width="390" alt="双语摘录扩展，示例中英文两侧均包含 1200 个样本">

## 加载

1. 从 [Releases](https://github.com/panandicoding/PaperWeave/releases) 下载 `PaperWeave-版本号-chrome.zip`，完整解压到保留使用的文件夹。使用源码时可直接选仓库的 `extension/`。
2. Chrome 打开 `chrome://extensions`，Edge 打开 `edge://extensions`。启用开发者模式，选择「加载已解压的扩展程序」，选中直接含 `manifest.json` 的文件夹。当前为开发者加载版，尚未上架商店。
3. 固定纸间图标。升级时替换文件夹中的文件，在扩展管理页重新加载。浏览器最低版本为 Chromium 106。

## 使用

- 在普通网页中选中文字，再点击纸间图标和「读取网页选区」。含汉字时追加到中文栏，否则追加到英文栏。可以直接粘贴并修改。内置 PDF 阅读器、浏览器设置页或嵌入式阅读器可能限制选区读取。
- 不启动桌面版也能编辑、查看字数、比对数字和复制双语。两侧数字提醒仅用于初筛。草稿随浏览器会话暂存，可点两次「清空」移除。浏览器重启或扩展重新加载可能清空草稿。
- 需要精修时，启动 1.6.0 或更高版本的纸间，确认端口与扩展一致，再点「送入本机工作台」。请只使用自己启动的纸间服务端口。工作台在新标签页创建一篇草稿，保留两侧文字，不触发模型。两侧空行分段数量不同则整段保留。
- 若端口错误或服务未启动，请启动正确服务并重试，避免重复发送创建多篇稿件。完整的翻译、改写、快照和 Word 导出在工作台中完成。

## 权限与隐私

| 权限 | 用途 |
| --- | --- |
| `activeTab`、`scripting` | 用户主动点击后读取当前网页主框架的选中文本 |
| `storage` | 会话中暂存摘录，持久保存端口偏好 |
| `alarms` | 清理两分钟内未领取的交接数据 |
| `externally_connectable` | 仅允许本机 127.0.0.1 网页请求交接，同时核对端口、标签页、主框架、一次性随机标识和有效期 |

扩展没有全站读取权限。它不记录浏览历史，不自动上传网页或调用模型，不保存 API Key。发送操作仅交接输入的标题与双语正文。工作台地址的片段只含扩展 ID 和一次性标识，完成交接后移除。导入稿件将保存在工作台数据库中，在扩展里清空不会删除已导入的稿件。

参考 Chrome 官方的 [activeTab](https://developer.chrome.com/docs/extensions/develop/concepts/activeTab)、[网页通信](https://developer.chrome.com/docs/extensions/reference/manifest/externally-connectable)和[本地加载说明](https://developer.chrome.com/docs/extensions/get-started/tutorial/hello-world)。
