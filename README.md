# 苏大未院公告

把苏州大学未来科学与工程学院的通知、奖惩助贷信息和教务处公告放进同一个收件箱。按关键词找回原文，或勾选几篇公告，整理成一条可以直接发到班群的消息。

[下载 Windows 源码包](https://github.com/tobi-songhana/school-notice-assistant/releases/latest) · [安装与升级](#安装与升级) · [更新日志](CHANGELOG.md) · [反馈问题](https://github.com/tobi-songhana/school-notice-assistant/issues)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/night.png">
  <img src="docs/images/day.png" alt="苏大未院公告收件箱，按日期查看教务处、学院通知与奖助信息">
</picture>

[日间模式](docs/images/day.png) · [夜间模式](docs/images/night.png) · [群分享预览](docs/images/share.png)　截图使用虚构内容，仅展示操作方式。

这是面向同学的非官方工具。**不需要配置 AI 就能同步、查阅、搜索和分享**。报名条件、截止时间和附件请以学校原文为准。

## 安装与升级

需要 Windows 和 [Python 3.13 或更新版本](https://www.python.org/downloads/windows/)，推荐 3.13。安装 Python 时请启用 Python Launcher，或将 Python 加入 PATH。同步受保护的教务处公告还需要 Google Chrome。

1. 在 [Releases](https://github.com/tobi-songhana/school-notice-assistant/releases/latest) 下载 `school-notice-assistant-*-windows.zip`，完整解压到可写目录。它包含源码和安装脚本，不是独立 EXE。
2. 双击 `install.bat`，首次安装需要联网下载 Python 依赖。看到 `Install complete` 后关闭窗口。
3. 双击 `启动学校公告助手.vbs`。默认浏览器会打开 [本机首页](http://127.0.0.1:8765/)。以后只需运行这一步。
4. 点 **同步公告**。首次同步回溯至 2025 年 7 月 1 日，之后按文章编号增量更新。打开首页本身不会触发同步。

**从旧版升级**：先点右上角「退出程序」，备份旧目录里的 `data/`。把新版解压到新目录，只复制原来的 `data/`，不要复制 `.venv/`，再执行上面的第 2、3 步。使用 Git 的同学也可以退出后执行 `git pull --ff-only`，再运行 `install.bat`。确认归档正常后再处理旧目录。

<details>
<summary>不使用双击脚本，改用 PowerShell</summary>

在项目根目录执行：

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\school-notice-assistant.exe
```

如果系统禁用了 VBScript，可以直接运行最后一行。服务只监听 `127.0.0.1:8765`。启动失败时请先检查是否已有实例在运行，或查看本机的 `data/app.log`，不要公开上传原始日志。

</details>

## 日常使用

- **找公告**：在首页输入标题或正文关键词，可按来源、年份缩小范围。点标题查看全文、附件名称和原文链接。附件内容不会自动下载。
- **整理班群消息**：点「生成群分享」，选择「本次新增」或「日期区间」，勾选公告、修改文字，再复制到群里。复制不会自动发送，也不会标记处理完成。确认后再点「本批处理完成」，可在「分享历史」中找回记录。
- **补摘要**：配置摘要模型后，点「生成摘要」补齐缺失或未通过校验的分享摘要。失败时不会用半截结果覆盖旧记录。转发前请检查内容和接收范围。
- **快捷键**：`/` 聚焦搜索，`J` / `K` 浏览列表，`Enter` 打开，`T` 切换主题，`?` 显示说明。系统启用减少动态效果时会关闭动效。

<details>
<summary>查看群分享示例</summary>

![可勾选、逐条编辑并复制的群分享草稿](docs/images/share.png)

</details>

## 教务处登录

遇到受保护的正文时，助手先验证上次保存的会话。有效就继续同步，不弹登录窗口。助手使用独立的 Chrome 环境，不读取日常浏览器的登录信息。会话有效期由学校决定。

- **不保存密码**：需要时在弹出的学校统一认证页手动登录。成功后助手仍会加密缓存会话。
- **自动登录**：在「设置 → 教务处登录」保存账号和密码。会话失效后，助手只在识别出可信的学校认证表单时自动尝试一次。验证码、额外验证或页面变化需要本人处理。若提交后没有验证成功，请核对账号密码并重新保存以解除暂停。
- **清除登录信息**：在设置中清除账号和登录态，不影响公告归档或日常 Chrome。旧版的 `jwc-session.bin` 不会自动导入。

## AI 与隐私

按需在「设置」中填写各模型的服务地址、模型名和 API Key。群分享摘要使用独立的**摘要模型**，只配置 Chat 并不会启用它。更换服务地址时请重新输入对应 Key。建议先测试连接，再试一篇公告，最后决定是否批量生成。

- **本机存储**：`data/notices.db` 保存公告、摘要和分享记录；`data/config.json` 保存模型地址、名称和开关。这些文件不是加密文档。不要把整个 `data/` 目录发给别人。
- **凭据**：`data/jwc-auth.bin` 和 `data/*.key` 由 Windows DPAPI 加密，通常只能由原电脑上的同一 Windows 用户解密。换电脑或 Windows 账号后请重新配置。
- **屏幕与设备**：设置页会明文回填教务密码，展开模型配置会显示对应 Key。只在可信的个人电脑使用，不要分享设置页截图、录屏或暴露本机端口。使用完可点「退出程序」。
- **联网范围**：同步时访问学校网站。使用外部模型时，相关公告标题、正文、查询或候选片段会按功能发送至所配置的服务，可能产生费用。不要将受限内容发给未经许可的服务。请遵守学校访问和信息分享规定。

<details>
<summary>开发与离线测试</summary>

在已安装的项目目录中执行，前端测试另需 Node.js 22 或更新版本：

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
.\.venv\Scripts\python.exe -m pytest
node --test tests/frontend_exit.test.cjs
```

测试使用本地样例、假传输层和临时目录，不调用真实学校或模型接口。[持续集成](https://github.com/tobi-songhana/school-notice-assistant/actions/workflows/python-tests.yml) 在 Windows 和 Linux 上运行；桌面使用仍面向 Windows。

</details>

## 许可

[Apache License 2.0](LICENSE) · Copyright 2026 袁朗。公告及附件权利归各自权利人所有。
