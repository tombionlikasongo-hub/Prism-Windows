<p align="center"><img src="assets/prism.png" width="88" alt="Prism"></p>
<h1 align="center">Prism for Windows</h1>
<p align="center">说一句「你好，棱镜，打开抖音」。从桌面浮窗开始，用中文操作电脑。</p>
<p align="center">
<a href="https://github.com/tombionlikasongo-hub/Prism-Windows/releases/latest/download/Prism-Windows-x64.zip"><strong>下载 Windows x64 便携版</strong></a> ·
<a href="https://github.com/tombionlikasongo-hub/Prism-Windows/releases/latest">发行说明与校验值</a> ·
<a href="https://github.com/tombionlikasongo-hub/Prism-Windows/actions/workflows/windows.yml">Windows 构建</a>
</p>

Prism 是 Windows 10 / 11 x64 上的中文桌面助手。把鼠标移到顶部，三片棱镜会展开，按住说话时，蓝色音轨随音量变化，下方同步显示识别文字。常用指令走本机，需要找屏幕上的按钮时再调用你选择的视觉模型。

[查看 Mac 与 Windows 动效对照](https://github.com/tombionlikasongo-hub/Prism-Windows/releases/download/v0.2.0/Prism-motion.gif) · 9 秒，同一时间和音量输入的离线渲染，非桌面录屏。

## 第一次使用

1. 下载 **Prism-Windows-x64.zip** 并完整解压。打开 **Prism/Prism.exe**，保留同级的 `_internal`、`models` 和 `Prism-MCP.exe`。便携版未签名，建议核对发行页的 SHA-256，无需管理员权限。旧版用户先退出旧程序，再解压到新目录。
2. 第一次打开会出现六步中文引导。点「预演示例」体验打开抖音的流程，也可以跳过。引导演示不操作桌面。在「更多设置 → 关于与更新」中可以重看。
3. 点顶部棱镜，输入「打开记事本」后按 Enter。右键进入设置。在「更多设置」中可以选麦克风、更改快捷键、速度、悬浮位置跟随和动效，或开启登录启动。更新检查默认关闭，只查询本仓库的公开版本，下载和安装由你决定。
4. 包内包含 Whisper Base、唤醒词和声纹模型。首次启动会校验模型并复制到本机，建议预留约 1 GB。需要说话时请允许桌面应用使用麦克风。个人密钥、声纹及 macOS 上的历史不会随安装包迁移。

| 快捷键 | 操作 |
| --- | --- |
| Ctrl + Shift + 空格 | 按住说话，松开提交，识别中的临时字幕不会触发操作 |
| Ctrl + Shift + P | 展开或收起面板 |
| Esc | 取消当前任务，已交给系统的动作无法撤回 |
| 连按两次 Esc 或 Ctrl + Shift + X | 紧急停止，同时关闭唤醒、看屏、MCP 和硬件连接 |

## 能做什么

| 示例 | 执行方式 |
| --- | --- |
| 打开计算器、打开微信 | 启动或切换到受支持的应用，第三方软件需已安装 |
| 打开抖音、打开 github.com | 默认浏览器直接访问已知站点或公开域名 |
| 打开下载文件夹、打开桌面的周报.pdf | 查找系统目录或唯一匹配的桌面文档，重名时停止 |
| 下一个视频、向上滚动三次、下一个标签页 | 在指针处滚动或向前台窗口发送快捷键 |
| 打开上次的网站、再滑一次 | 使用本机最近匹配的快捷记忆 |
| 点击这里、双击鼠标位置 | 本机预览坐标并等待手动确认 |
| 看看屏幕上有什么、点击搜索按钮、拖动滑块 | 启用看屏后识别内容或定位目标，核对预览后执行 |
| 打开抖音，搜索人工智能，然后播放第一个视频 | 先在本机打开网站，后续视情况看屏、定位、输入和确认。具体步骤取决于页面、登录状态和模型结果 |

可在「更多设置 → 执行与隐私」选择直接控制、仅预演、指引或后台打开。预演和指引不操作鼠标键盘，涉及模型时仍可能计费。指引会在目标位置显示光环、箭头和序号。后台模式仅支持启动和打开请求，系统可能把窗口切到前台。多步任务最多 12 步，按 150 秒期限检查，遇到重复目标、场景变化、超时或不可识别的操作会停止。启动请求成功并不保证网页或文档加载完毕。

## 语音与确认

- 免按键唤醒默认关闭。开启后麦克风会持续工作，可先在「更多设置 → 语音与唤醒」开启「仅试听」，再收起设置，连续说「你好，棱镜，打开抖音」。附近的人和播放的录音也可能触发。
- 想减少误唤醒，可分三次点「录入声纹」，每次读一句完整的话，再开启「仅限本人唤醒」。声纹只筛选免按键唤醒，有误识别的可能，不能代替身份认证。
- 默认内置 Whisper 在 CPU 上执行。支持中文、英文和自动识别，命令解析以中文为主。可自行下载并校验约 564 MB 的 Turbo，安装时另预留 1.7 GB。载入失败会回退 Base。可选的独立本机转写只将完整指令音频交给 `127.0.0.1:8178/v1/audio/transcriptions`，仅在信任本地服务时开启。
- 开启「普通确认框自动收音」后，等待确认框出现，再单独说「执行」或「取消」。旁人、录音或同音误识别都有风险。启用本人声纹筛选时改用手动确认。**识别到付款、转账、签约、含糊的确认按钮等操作时，必须逐步点击，超时取消。** 关键词和模型判断可能出错，操作前请核对位置、金额、收件人和条款。遇到密码、验证信息或高风险系统操作可能直接拒绝。
- 结果朗读默认关闭。可选本机 Windows 声音，也可单独开启 OpenAI 合成语音。云端朗读使用独立 OpenAI 密钥，会发送筛选后的结果文字，可能含个人信息并产生费用。请留意所选音频服务。

## 配置模型和余额

**源码和安装包不提供任何个人密钥。** 在主设置面板输入自己的 DeepSeek API 密钥，保存或删除都在本机进行。可手动[查询余额](https://api-docs.deepseek.com/api/get-user-balance/)。选择 DeepSeek 且已存密钥时，展开面板可自动刷新余额，两次自动请求至少间隔 60 秒。该选项可关闭，空闲时没有余额轮询。

看屏默认关闭，保存密钥后需单独开启。默认模型为 `deepseek-flash`。「模型与服务」还提供 OpenRouter、OpenAI、Anthropic 和 Gemini 的视觉接口，需自行填写可用的模型名和对应密钥。也可选择已安装在本机的 Ollama 视觉模型，使用 `127.0.0.1:11434`。切换模型、偏好内容或扩大共享范围后，需重新开启看屏。

- 「我的 ChatGPT 套餐」是实验性入口，需另行安装可通过签名校验且支持工具隔离的官方 Windows Codex CLI 并用 ChatGPT 登录。选择并启用看屏后，CLI 会使用本机配置和登录。无法确认登录类型、服务方或工具隔离就停止，不会回退到个人 API 密钥。Prism 不读取 CLI 登录文件。
- 优先匹配本机指令和已记住的网站。陌生网站可把名称交给模型建议域名，首次须核对地址。模型建议不能保证是官网。
- 看屏会按需把指令、所选窗口或整个主屏幕的画面、已完成的动作类型及坐标交给当前模型，可能多次请求并计费。OpenRouter 还会把请求路由给模型提供方。请提前隐藏隐私窗口。窗口模式仅允许操作所选的前台窗口，无法独立取图时停止。
- 只有手动开启「允许将下方偏好附加到看屏请求」才附加偏好。应用专属指令只在程序名与当前前台窗口匹配时使用。不要填写密钥或敏感资料。

## MCP 与 Prism Core

在「更多设置 → MCP 接入」主动开启本次会话，复制界面生成的配置到支持 stdio 的 MCP 客户端，然后收起设置。便携版通过同目录下的 `Prism-MCP.exe` 连接运行中的 Prism。命名管道仅用于本机通信，不开放 HTTP 端口。只有可信客户端才能使用。截图经手动批准后会交给客户端，其后续处理取决于客户端设置。

| MCP 工具 | 用途 |
| --- | --- |
| `freefall_observe`、`freefall_decide`、`freefall_point` | 请求一张截图、询问画面、仅指引目标 |
| `freefall_run_task`、`freefall_act` | 提交自然语言任务或限定格式的操作。默认为预演，外部任务与实际执行步骤需手动确认 |
| `freefall_task_status`、`freefall_tasks` | 查看本次连接的任务进度和结果 |
| `freefall_set_mode`、`freefall_stop` | 在本机许可范围内选择模式或停止 |

「Prism Core」支持已载入 Core R1 固件的 ESP32-S3 N16R8。用原生 USB 口连接，选 COM 口和裸板或完整机芯，先检查握手和灯光，再明确开启本次控制。裸板可用 BOOT 按住说话，完整机芯可选 INMP441、触摸和旋钮。双击可停止。设备无法批准确认框。此包不刷写开发板。

## 本机数据和验证范围

本机目录为 `%LOCALAPPDATA%\PrismWindows`。各服务的密钥、声纹特征、偏好和最近 100 条任务记录使用当前 Windows 用户的 [DPAPI](https://learn.microsoft.com/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata) 加密。同一用户身份下的软件仍可能访问这些数据。任务回放只展示步骤，不会重复执行。记录会尝试隐藏输入内容及敏感标题，不存录音和截图。

`shortcuts.json` 是最多 64 项的本地明文快捷记忆，含站点域名和规范化操作。可在设置里选择关闭、删除单项或清空各类记录。不要分享本机目录。卸载时先关闭登录启动，再退出程序，删除解压目录和本机目录。反馈问题时请去掉密钥、余额、录音、文档名和私人截图。

Windows 版按原生 Win32 与 Tk 实现。Windows 工作流检查离线模型推理、窗口绘制、加密、命名管道及打包后的两个程序。测试不使用个人账户、真实麦克风、外接机芯或真实桌面点击。不同 DPI、声卡、驱动与第三方页面的表现仍需在实际设备上验证。Windows CPU 推理速度与 macOS GPU 版本存在差异。当前采用本机唤醒、预识别和按需取图，不提供持续向云端传输音频和桌面的 Live 模式。

## 从源码运行

在 Windows x64 安装含 Tcl/Tk 的 Python 3.12，进入项目目录，用 PowerShell 执行以下命令。

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m unittest discover -v
.\.venv\Scripts\python.exe -m prism.models models
.\.venv\Scripts\python.exe -m prism --self-test
.\.venv\Scripts\python.exe -m prism
```

省略模型下载时，可直接运行最后一条命令，以文字模式体验。自检需要完整模型，会检查界面、推理组件和 Windows 用户加密，不读取用户密钥、麦克风或真实屏幕。

### 构建便携版

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller==6.22.3
.\.venv\Scripts\python.exe scripts/build.py
Get-FileHash .\out\Prism-Windows-x64.zip -Algorithm SHA256
```

构建脚本运行打包后的程序自检，再写出 ZIP 和 SHA256SUMS。自动构建见 [Windows 工作流](.github/workflows/windows.yml)。提交改动前请运行测试，勿提交本地配置、模型、音频或私有证书。

## 许可与致谢

Windows 实现采用 [MIT 许可证](LICENSE)。Prism 的交互设计起源于基于 [Freefall](https://github.com/walidboulanouar/freefall) 的桌面项目。第三方模型和运行库各自遵循原许可，详见 [第三方说明](THIRD_PARTY.md)。
