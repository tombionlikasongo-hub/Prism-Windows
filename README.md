<p align="center"><img src="assets/prism.png" width="88" alt="Prism"></p>
<h1 align="center">Prism for Windows</h1>
<p align="center">说一句「你好，棱镜，打开抖音」。从桌面浮窗开始，用中文操作电脑。</p>
<p align="center">
<a href="https://github.com/tombionlikasongo-hub/Prism-Windows/releases/latest/download/Prism-Windows-x64.zip"><strong>下载 Windows x64 便携版</strong></a> ·
<a href="https://github.com/tombionlikasongo-hub/Prism-Windows/releases/latest">发行说明与校验值</a> ·
<a href="https://github.com/tombionlikasongo-hub/Prism-Windows/actions/workflows/windows.yml">Windows 构建</a>
</p>

Prism 是面向 Windows 10 / 11 x64 的中文桌面语音助手。通过本地 Whisper、唤醒词识别和可选声纹筛选，把说话或打字转成单步操作。日常快捷指令不用注册账号，也不用配置密钥。需要根据屏幕内容定位目标时，可以自行接入 DeepSeek。

## 第一次使用

1. 从 [Releases](https://github.com/tombionlikasongo-hub/Prism-Windows/releases) 下载 **Prism-Windows-x64.zip**，完整解压后运行 **Prism/Prism.exe**。保留同目录的 `_internal` 和 `models`。预览版未签名，建议先核对 SHA-256，无需管理员权限。
2. 先在输入框键入「打开记事本」，按 Enter。也可以点「示例」选一条，确认后再发出。
3. 待语音模型就绪，按住 **Ctrl + Shift + 空格** 说话，松开执行。请允许桌面应用访问麦克风。按 **Ctrl + Shift + P** 展开或收起，按 **Esc** 取消当前任务。已交给系统的操作无法撤回。
4. 右键点击浮窗进入设置。要免按键，请主动开启唤醒，然后连着说「你好，棱镜，打开下载文件夹」。想筛选说话人，先分三次点击「录入声纹」，每次自然朗读一句完整的话，再开启「仅限本人唤醒」。设置面板打开时不会执行语音指令，收起面板后再试。

发行包已包含本地模型，首次启动会校验并复制到当前用户目录。建议为解压和本地模型副本预留约 1 GB。快捷键冲突时可用浮窗按钮。

## 试试这些指令

| 你说 | Prism 做什么 |
| --- | --- |
| 打开计算器、打开微信 | 启动或切换受支持的应用，第三方软件需预先安装到支持的位置 |
| 打开抖音、打开 github.com | 用默认浏览器访问已知站点或公开域名 |
| 打开下载文件夹、打开桌面的周报.pdf | 查找系统目录或唯一匹配的桌面文档，遇到重名先停下 |
| 向下滚动、下一个视频、向上滚动三次 | 在鼠标所在位置滚动，连续滚动时移动鼠标即可中止 |
| 下一个标签页、向下翻一页 | 向前台窗口发送相应快捷键 |
| 打开上次的网站、再滑一次 | 从本机快捷记忆中选取最近的匹配项 |
| 点击这里 | 在主屏幕预览鼠标位置，等待手动确认 |
| 看看屏幕上有什么、点击右上角的搜索按钮 | 需要先配置并开启看屏。模型可回答问题或给出一处建议目标 |

每次说一条即可。说话时会尝试预识别，最终结果才可触发操作。短句、背景音、口音、软件安装位置和窗口焦点都可能影响结果。已发出启动请求不代表网页或文档已加载完毕。

## 自己配置 DeepSeek

**安装包和源码均不提供密钥。** 在设置的 DeepSeek 区域输入自己的 API 密钥并保存。点击「查询余额」才发起[余额请求](https://api-docs.deepseek.com/api/get-user-balance/)，不会定时轮询。可以在同一位置删除密钥。

「允许模型看屏」默认关闭，保存密钥后也需单独开启。开启后，本地匹配优先。需看屏的最终指令与当时的**整个主屏幕截图**会发送至 [DeepSeek 视觉接口](https://api-docs.deepseek.com/guides/vision/)，使用 `deepseek-flash`，可能产生费用。请先隐藏敏感窗口。没有多轮自主操作，模型无法直接执行脚本。模型建议的点击和滚动需要手动核对位置，20 秒后自动取消。

## 隐私与边界

- 本地语音识别不上传录音。开启免按键唤醒后麦克风会持续工作，附近的人或播放的录音也可能触发。声纹只筛选免按键唤醒，可能误识别，不能用作身份认证。启动时免按键和看屏均关闭。
- 本机目录为 `%LOCALAPPDATA%\PrismWindows`。`voiceprint.dat` 存声纹特征，`deepseek.dat` 存用户自行填写的密钥，分别使用当前 Windows 用户的 [DPAPI](https://learn.microsoft.com/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata) 加密。同一用户身份下的软件可能访问这些数据。不要提交或分享这个目录。
- `shortcuts.json` 是最多 64 项的本地明文快捷记忆，包括域名和规范化操作，不保存完整语音、原始指令或桌面文档名。可在设置里单独清除记忆、删除声纹和密钥。彻底移除时，退出 Prism 后删除解压目录及本机目录。
- 识别出的支付、转账、签约等指令会被拦下，需在目标应用中自行完成。位置预览和关键词过滤有局限，确认前请核对实际内容。切勿用它处理敏感交易。
- 打开网站会使用浏览器和网络。源码版按需从 GitHub 下载模型，无需云服务密钥。反馈问题时请去掉密钥、余额、录音、文档名和截图中的私人信息。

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
