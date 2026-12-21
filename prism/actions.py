"""Local, single-intent Windows commands. No model responses or scripts are executed.

Parsing never touches the desktop or network. The executor accepts only small,
typed operations and revalidates targets. Pointer clicks require the UI's own
target check and manual confirmation and cannot be replayed from memory.
"""

from __future__ import annotations

import ctypes as c
import hashlib
import ipaddress
import json
import os
import re
import socket
import stat
import tempfile
import unicodedata
import uuid
from ctypes import wintypes as w
from dataclasses import dataclass
from pathlib import Path
from threading import Event, RLock


@dataclass(frozen=True)
class Plan:
    kind: str
    label: str
    target: str = ""
    count: int = 1


_SITES = {
    "抖音": "www.douyin.com",
    "douyin": "www.douyin.com",
    "斗音": "www.douyin.com",
    "抖因": "www.douyin.com",
    "youtube": "www.youtube.com",
    "油管": "www.youtube.com",
    "哔哩哔哩": "www.bilibili.com",
    "b站": "www.bilibili.com",
    "bilibili": "www.bilibili.com",
    "百度": "www.baidu.com",
    "baidu": "www.baidu.com",
    "必应": "www.bing.com",
    "谷歌": "www.google.com",
    "google": "www.google.com",
    "github": "github.com",
    "知乎": "www.zhihu.com",
    "小红书": "www.xiaohongshu.com",
    "微博": "weibo.com",
    "腾讯新闻": "news.qq.com",
    "维基百科": "zh.wikipedia.org",
    "淘宝": "www.taobao.com",
    "京东": "www.jd.com",
}
# https://learn.microsoft.com/windows/win32/shell/knownfolderid
# FOLDERID values, rather than hard-coded paths: Known Folders can be redirected.
_FOLDER_IDS = {
    "桌面": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
    "下载": "374DE290-123F-4565-9164-39C4925E467B",
    "文档": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "图片": "33E28130-4E1E-4676-835A-98395C3BC3BB",
    "音乐": "4BD8D571-6D19-48D3-BE97-422220080E43",
    "视频": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
}
_PROGRAM_FOLDERS = ("905E63B6-C1BF-494E-B29C-65B732D3D21A", "7C5A40EF-A0FB-4BFC-874A-C0F2E0B9FA8E")
_BUILTINS = {"计算器": "calc.exe", "记事本": "notepad.exe", "画图": "mspaint.exe"}
# Only these executables in system installation roots are eligible. A
# registered App Path is a candidate, never authority to run a command line.
_APPS = {
    "微信": ("Tencent/Weixin/Weixin.exe", "Tencent/WeChat/WeChat.exe"),
    "企业微信": ("WXWork/WXWork.exe", "Tencent/WXWork/WXWork.exe"),
    "腾讯会议": ("Tencent/WeMeet/wemeetapp.exe", "Tencent/WeMeet/WeMeet.exe"),
    "飞书": ("Feishu/Feishu.exe", "Lark/Lark.exe"),
    "钉钉": ("DingDing/DingtalkLauncher.exe", "DingDing/DingTalk.exe"),
    "QQ": ("Tencent/QQNT/QQ.exe", "Tencent/QQ/Bin/QQ.exe"),
    "网易云音乐": ("NetEase/CloudMusic/cloudmusic.exe",),
    "Edge": ("Microsoft/Edge/Application/msedge.exe",),
    "Chrome": ("Google/Chrome/Application/chrome.exe",),
    "Firefox": ("Mozilla Firefox/firefox.exe",),
    "Brave": ("BraveSoftware/Brave-Browser/Application/brave.exe",),
    "Word": ("Microsoft Office/root/Office16/WINWORD.EXE",),
    "Excel": ("Microsoft Office/root/Office16/EXCEL.EXE",),
    "PowerPoint": ("Microsoft Office/root/Office16/POWERPNT.EXE",),
    "VS Code": ("Microsoft VS Code/Code.exe",),
}
_BROWSERS = ("Edge", "Chrome", "Firefox", "Brave")
_APP_ALIASES = {a.replace(" ", "").lower(): a for a in [*_APPS, *_BUILTINS, "资源管理器", "设置"]}
_APP_ALIASES.update(
    {
        "wechat": "微信",
        "weixin": "微信",
        "wecom": "企业微信",
        "lark": "飞书",
        "系统设置": "设置",
        "windows设置": "设置",
        "计算机": "资源管理器",
        "文件资源管理器": "资源管理器",
        "文件管理器": "资源管理器",
        "此电脑": "资源管理器",
        "谷歌浏览器": "Chrome",
        "googlechrome": "Chrome",
        "chrome浏览器": "Chrome",
        "edge浏览器": "Edge",
        "微软浏览器": "Edge",
        "microsoftedge": "Edge",
        "火狐": "Firefox",
        "火狐浏览器": "Firefox",
        "ppt": "PowerPoint",
        "calculator": "计算器",
        "notepad": "记事本",
        "paint": "画图",
    }
)
_KEYS = {
    "下一个标签页": (0x11, 9),
    "上一个标签页": (0x11, 0x10, 9),
    "向下翻一页": (0x22,),
    "向上翻一页": (0x21,),
}
_DEFER = re.compile(
    r"支付|付款|付钱|转账|转帐|汇款|收款|打款|钱包|余额|银行|红包|购买|下单|结算|充值|扣款|交易|"
    r"合同|签字|签名|签署|签约|协议|密码|口令|密钥|验证码|账号|账户|登录|身份|隐私|个人资料|"
    r"个人信息|住址|手机号|通讯录|护照|证件|病历|工资|银行卡|贷款|账单|退款|汇钱|转钱|理财|股票|认购|"
    r"轉帳|轉賬|匯款|錢包|銀行|簽字|簽署|簽約|協議|密碼|帳戶|隱私|個人資料|"
    r"取消|不要|别再|不用了|算了|停止|删除|撤回|撤销|改成|改为|改名|重命名|分享|发给|发送|"
    r"提交|打印|复制|粘贴|输入|上传|搜索|运行|执行|脚本|终端|编辑|修改|关闭|"
    r"\b(?:pay|payment|bank|sign|contract|password|login|private|cancel|delete|run|execute)\b",
    re.IGNORECASE,
)
_COMPOUND = re.compile(
    r"然后|接着|之后|并且|并|再|顺便|同时|接下去|[，,;；、]|"
    r"\b(?:and|then|or|after|instead)\b",
    re.IGNORECASE,
)
_DANGEROUS = re.compile(
    r"(^|\.)(?:exe|msi|com|bat|cmd|ps1|vbs|js|jar|py|scr|dll|reg|lnk|url|hta|html?|appx|msix|"
    r"docm|xlsm|pptm|iso|zip|rar|7z|cpl|pif|scf|sh|wsf|svg|chm|msp|vbe|inf)(?:\.|$)",
    re.IGNORECASE,
)
_FORMATS = {
    "word": ("docx", "doc"),
    "excel": ("xlsx", "xls"),
    "pdf": ("pdf",),
    "ppt": ("ppt", "pptx"),
    "powerpoint": ("ppt", "pptx"),
    "markdown": ("md", "markdown"),
}
_DOCUMENTS = {s for items in _FORMATS.values() for s in items} | {
    "txt",
    "md",
    "png",
    "jpg",
    "jpeg",
    "bmp",
    "webp",
    "gif",
    "csv",
    "rtf",
}
_TYPED = re.compile(
    r"(?:的)?(?:这个|这份|那份|那个)?\s*(?<![a-z.])(word|excel|ppt|powerpoint|pdf|markdown)"
    r"\s*(?:文件|文档|表格|演示文稿|幻灯片)?$",
    re.IGNORECASE,
)
_PREFIX = re.compile(r"^(?:(?:请你|请|麻烦你|麻烦|帮我|给我|可以|能不能|please )\s*){0,4}")
_OPEN = re.compile(
    r"(?:(?:打开|点开|启动|开启|进入|访问|切到|切换到|切回|调出)\s*(?:一下)?\s*"
    r"(?:我的|我(?=桌面))?\s*|(?:open|launch|switch to) (?:my )?)(.+)",
    re.IGNORECASE,
)
_FORMS = str.maketrans(
    "開動個標籤頁換滾瀏覽請幫給煩啟調進應軟這飛書預設認備錄計機郵訪達釘網樂曆時鐘項檔夾載點擊頁籤",
    "开动个标签页换滚浏览请帮给烦启调进应软这飞书预设认备录计机邮访达钉网乐历时钟项档夹载点击页签",
)
_DIGITS = "零一二三四五六七八九十"
_NUMBERS = {s: i for i, s in enumerate(_DIGITS)} | {"两": 2, "二十": 20}
_NUMBERS.update({"十" + _DIGITS[i]: 10 + i for i in range(1, 10)})
_MAX_REPEAT = 20
_PRIVATE_NAMES = frozenset(
    """
localhost local internal intranet private corp lan home localdomain test invalid onion arpa
login auth account bank wallet pay payment paypal alipay checkout transfer billing password signing contract
docusign zip mov exe appx signin oauth accounts banking payments stripe recharge passwd verify verification
transaction secure card finance financial cash credit trade invest idcard profile privacy contracts esign sign
agreement agreements
""".split()
)


def _public(host: str) -> bool:
    parts = host.split(".")
    return (
        len(host) <= 253
        and len(parts) >= 2
        and bool(re.fullmatch("[a-z]{2,24}", parts[-1]))
        and parts[-1] != "example"
        and parts[-1] not in _DOCUMENTS
        and (parts[-1] == "com" or not _DANGEROUS.fullmatch(parts[-1]))
        and not any(
            host == d or host.endswith("." + d)
            for d in ("nip.io", "sslip.io", "lvh.me", "localtest.me", "localhost.direct")
        )
        and all(
            p not in _PRIVATE_NAMES
            and not p.startswith("xn--")
            and re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", p)
            for p in parts
        )
    )


def _public_dns(host: str) -> None:
    # DNS is never consulted for speculative transcripts.
    addresses = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    if not addresses:
        raise ValueError("无法解析网站地址。")
    for info in addresses:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global or ip.is_multicast:
            raise ValueError("网站指向非公开地址，已取消。")


def _normalized(text: str) -> str:
    return "".join(ch for ch in text.casefold() if ch.isalnum())


def _doc_parts(query: str) -> tuple[str, set[str]]:
    if not re.fullmatch(r"[\w ()（）《》·.-]{1,120}", query) or ".." in query or query.startswith("."):
        raise ValueError("只能按桌面文件名查找。")
    allowed = _DOCUMENTS
    suffix = Path(query).suffix.lower().lstrip(".")
    if suffix:
        if suffix not in allowed:
            raise ValueError("不支持这种文件类型。")
        query = Path(query).stem
        allowed = {suffix}
    elif m := _TYPED.search(query):
        allowed = set(_FORMATS[m[1].lower()])
        query = query[: m.start()].strip()
    if (
        _DANGEROUS.search(query)
        or not _normalized(query)
        or query in {"文件", "文档", "表格", "图片", "所有文件", "文件夹"}
    ):
        raise ValueError("请说出明确的普通文档名称。")
    return _normalized(query), allowed


def _desktop(root: Path, query: str) -> Path:
    words, formats = _doc_parts(query)
    exact, possible = [], []
    for p in root.iterdir():
        if (
            p.name.startswith((".", "~"))
            or p.suffix[1:].lower() not in formats
            or _DANGEROUS.search(p.stem)
            or not p.name.isprintable()
        ):
            continue
        name = _normalized(p.stem)
        if name != words and not (
            len(words) >= 3 and words in name and re.findall(r"\d+", words) == re.findall(r"\d+", name)
        ):
            continue
        st = p.lstat()
        if (
            not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or getattr(st, "st_file_attributes", 0) & 0x406
        ):  # hidden, system or reparse point
            continue
        (exact if name == words else possible).append(p)
    hits = exact or possible
    if len(hits) > 1:
        raise ValueError("桌面有多个匹配项，请提供完整文件名和后缀。")
    if not hits:
        raise ValueError("桌面上没有匹配的普通文档。")
    return hits[0]


def _nav(text: str) -> Plan | None:
    if text in ("点击这里", "点一下这里", "双击这里", "点击鼠标位置", "双击鼠标位置", "点击鼠标所在位置"):
        return Plan("click", text, count=2 if "双击" in text else 1)
    text = re.sub(r"前(?=一?个?标签)", "上", text)
    text = re.sub(r"后(?=一?个?标签)", "下", text)
    if m := re.fullmatch(r"(?:切换到|切到|切换|换到|跳到|转到)?([上下])一?个?标签[页夜耶]?", text):
        return Plan("key", m[1] + "一个标签页", m[1] + "一个标签页")
    if text in {"上一页", "下一页", "上页", "下页"}:
        text = text[0] + "翻一页"
    if m := re.fullmatch(r"(?:往|向)?([上下])(?:翻|滑|滚动)一?[页屏]", text):
        target = "向" + m[1] + "翻一页"
        return Plan("key", target, target)
    if m := re.fullmatch(r"(?:往|向)?([上下])(?:滚动|滚|滑动|滑|翻)(一下|一点点|一点)?", text):
        return Plan("scroll", text, str((120 if "点" in (m[2] or "") else 360) * (-1 if m[1] == "下" else 1)))
    text = re.sub(r"^(?:滑动到|切换到|换到|跳到)(?=[上下]一[个条](?:短)?视频$)", "", text)
    m = re.fullmatch(
        r"(?:向|往)?([上下])?(?:刷|滑动|滑|翻|播放|换|看|切换到)?"
        r"([0-9零一二三四五六七八九十两]+)?(?:个|条)?(?:短)?视频",
        text,
    )
    if not m:
        m = re.fullmatch(r"(?:往|向)?([上下])(?:滚动|滑动|滚|滑|刷)([0-9零一二三四五六七八九十两]+)次", text)
    if m and (m[1] or "刷" in text):
        raw = m[2] or "一"
        count = int(raw) if raw.isascii() else _NUMBERS.get(raw, 0)
        if not 1 <= count <= _MAX_REPEAT:
            return Plan("blocked", f"每次最多滚动 {_MAX_REPEAT} 次，请指定有效次数。")
        return Plan("scroll", text, "360" if m[1] == "上" else "-360", count)
    if m := re.fullmatch(r"(?:短)?视频(?:向|往)?([上下])滑(?:动)?(?:一下)?", text):
        return Plan("scroll", text, "360" if m[1] == "上" else "-360")
    return None


def _windows() -> None:
    if os.name != "nt":
        raise OSError("此操作需要 Windows 桌面。")


def _folder(guid: str) -> Path:
    _windows()
    ident = (c.c_ubyte * 16).from_buffer_copy(uuid.UUID(guid).bytes_le)
    buf = c.c_wchar_p()
    find = c.windll.shell32.SHGetKnownFolderPath
    find.argtypes = (c.c_void_p, c.c_uint32, c.c_void_p, c.POINTER(c.c_wchar_p))
    try:
        if find(c.byref(ident), 0, None, c.byref(buf)) or not buf.value:
            raise OSError("无法获取系统目录。")
        path = Path(buf.value)
        if not path.is_absolute() or path.drive.startswith("\\"):
            raise ValueError("不支持网络文件夹。")
        return path
    finally:
        if buf:
            c.windll.ole32.CoTaskMemFree(buf)


def _system(exe: str) -> Path:
    buf = c.create_unicode_buffer(32768)
    size = c.windll.kernel32.GetSystemDirectoryW(buf, len(buf))
    if not 0 < size < len(buf):
        raise OSError("无法找到 Windows 系统目录。")
    return Path(buf.value) / exe


def _registered(exe: str):
    import winreg

    for registry in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                key = "SOFTWARE\\Microsoft\\Windows\\CurrentVersion\\App Paths\\" + exe
                with winreg.OpenKey(registry, key, 0, winreg.KEY_READ | view) as k:
                    value, kind = winreg.QueryValueEx(k, "")
                if kind == winreg.REG_EXPAND_SZ:
                    value = winreg.ExpandEnvironmentStrings(value)
                if isinstance(value, str):
                    path = Path(value.strip('"'))
                    if path.name.lower() == exe.lower():
                        yield path
            except OSError:
                continue


def _application(name: str) -> Path:
    _windows()
    if name in _BUILTINS:
        return _system(_BUILTINS[name])
    roots = [_folder(g).resolve() for g in _PROGRAM_FOLDERS]
    for relative in _APPS[name]:
        exe = Path(relative).name
        candidates = [root / relative for root in roots] + list(_registered(exe))
        for p in candidates:
            if not any(p.is_relative_to(root) for root in roots) or ".." in p.parts:
                continue
            try:
                resolved = p.resolve(strict=True)
            except (OSError, RuntimeError):
                continue
            if (
                resolved.name.lower() == exe.lower()
                and resolved.is_file()
                and any(resolved.is_relative_to(root) for root in roots)
            ):
                return resolved
    raise ValueError(f"没有在 Program Files 中找到 {name}，请确认已安装。")


def _activate(exe: Path) -> bool:
    """Prefer an existing visible top-level window of the exact application."""
    user, kernel = c.windll.user32, c.windll.kernel32
    user.GetWindowThreadProcessId.argtypes = (w.HWND, c.POINTER(w.DWORD))
    callback_type = c.WINFUNCTYPE(c.c_int, c.c_void_p, c.c_ssize_t)
    kernel.OpenProcess.restype = c.c_void_p
    found = []

    @callback_type
    def visit(handle, _):
        hwnd = c.c_void_p(handle)
        if not user.IsWindowVisible(hwnd) or not user.GetWindowTextLengthW(hwnd):
            return 1
        pid = w.DWORD()
        if not user.GetWindowThreadProcessId(hwnd, c.byref(pid)):
            return 1
        process = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if process:
            try:
                buf = c.create_unicode_buffer(32768)
                size = c.c_uint32(len(buf))
                if (
                    kernel.QueryFullProcessImageNameW(c.c_void_p(process), 0, buf, c.byref(size))
                    and Path(buf.value) == exe
                ):
                    found.append(hwnd)
                    return 0
            finally:
                kernel.CloseHandle(c.c_void_p(process))
        return 1

    user.EnumWindows(visit, 0)
    if not found:
        return False
    hwnd = found[0]
    if user.IsIconic(hwnd):
        user.ShowWindow(hwnd, 9)  # SW_RESTORE
    if not user.SetForegroundWindow(hwnd):
        raise OSError("应用已运行，Windows 暂不允许切换到该窗口。")
    return True


def _launch(name: str) -> None:
    _windows()
    if name == "设置":
        os.startfile("ms-settings:")
        return
    if name == "资源管理器":
        os.startfile(str(_folder(_FOLDER_IDS["文档"])))
        return
    if name == "浏览器":
        for browser in _BROWSERS:
            try:
                exe = _application(browser)
            except ValueError:
                continue
            break
        else:
            raise ValueError("没有找到受支持的浏览器。")
    else:
        exe = _application(name)
    if not _activate(exe):
        os.startfile(str(exe))


class _Point(c.Structure):
    _fields_ = [("x", c.c_int32), ("y", c.c_int32)]


class _Mouse(c.Structure):
    _fields_ = [
        ("dx", c.c_int32),
        ("dy", c.c_int32),
        ("mouseData", c.c_uint32),
        ("dwFlags", c.c_uint32),
        ("time", c.c_uint32),
        ("dwExtraInfo", c.c_size_t),
    ]


class _Keyboard(c.Structure):
    _fields_ = [
        ("wVk", c.c_uint16),
        ("wScan", c.c_uint16),
        ("dwFlags", c.c_uint32),
        ("time", c.c_uint32),
        ("dwExtraInfo", c.c_size_t),
    ]


class _Payload(c.Union):
    _fields_ = [("mi", _Mouse), ("ki", _Keyboard)]


class _Input(c.Structure):
    _fields_ = [("type", c.c_uint32), ("payload", _Payload)]


def _foreground() -> int:
    _windows()
    fg = c.windll.user32.GetForegroundWindow
    fg.restype = c.c_void_p
    hwnd = fg()
    if not hwnd:
        raise OSError("没有活动窗口。")
    return hwnd


def _guard_input() -> None:
    _windows()
    if any(
        c.windll.user32.GetAsyncKeyState(k) & 0x8000 for k in (1, 2, 4, 0x10, 0x11, 0x12, 0x1B, 0x5B, 0x5C)
    ):
        raise ValueError("请先松开鼠标按键、Esc 和修饰键。")


def _send(events: list[_Input]) -> None:
    _guard_input()
    data = (_Input * len(events))(*events)
    sent = c.windll.user32.SendInput(len(data), data, c.sizeof(_Input))
    if sent != len(data):
        # A short write may have left a button or modifier depressed. Only
        # attempt the matching release events, never retry the action.
        if sent:
            releases = [
                e
                for e in events[sent:]
                if (e.type == 1 and e.payload.ki.dwFlags & 2) or (e.type == 0 and e.payload.mi.dwFlags & 4)
            ]
            if releases:
                c.windll.user32.SendInput(
                    len(releases), (_Input * len(releases))(*releases), c.sizeof(_Input)
                )
        raise OSError("Windows 未完整接收操作，已停止。")


def _press(keys: tuple[int, ...]) -> None:
    def key(vk, up):
        flags = (2 if up else 0) | (1 if 0x21 <= vk <= 0x28 else 0)
        return _Input(1, _Payload(ki=_Keyboard(wVk=vk, dwFlags=flags)))

    _send([key(k, False) for k in keys] + [key(k, True) for k in reversed(keys)])


def cursor_position() -> tuple[int, int]:
    _windows()
    p = _Point()
    if not c.windll.user32.GetCursorPos(c.byref(p)):
        raise OSError("无法读取鼠标位置。")
    return p.x, p.y


def _position(x: int, y: int) -> None:
    _guard_input()
    if any(type(n) is not int or not -(2**31) <= n < 2**31 for n in (x, y)):
        raise ValueError("鼠标坐标无效。")
    if not c.windll.user32.SetCursorPos(x, y) or cursor_position() != (x, y):
        raise OSError("无法定位鼠标，操作已取消。")


def click_at(x: int, y: int) -> None:
    """Caller must have checked the target and received explicit approval."""
    _position(x, y)
    _send([_Input(0, _Payload(mi=_Mouse(dwFlags=flag))) for flag in (2, 4)])


def scroll_at(x: int, y: int, delta: int) -> None:
    if type(delta) is not int or not 0 < abs(delta) <= 1200:
        raise ValueError("滚动幅度无效。")
    _position(x, y)
    _send([_Input(0, _Payload(mi=_Mouse(dwFlags=0x800, mouseData=delta & 0xFFFFFFFF)))])


# No accelerator capable of launching a command shell, pasting unknown clipboard
# contents, changing system settings, or switching out of the bound application.
KEYS = {
    "enter": (13,),
    "tab": (9,),
    "shift+tab": (16, 9),
    "escape": (27,),
    "up": (38,),
    "down": (40,),
    "left": (37,),
    "right": (39,),
    "home": (36,),
    "end": (35,),
    "pageup": (33,),
    "pagedown": (34,),
    "ctrl+a": (17, 65),
    "ctrl+f": (17, 70),
    "ctrl+tab": (17, 9),
    "ctrl+shift+tab": (17, 16, 9),
}


def press_key(key: str) -> None:
    if key not in KEYS:
        raise ValueError("不允许这个组合键。")
    _press(KEYS[key])


def type_text(value: str) -> None:
    """One Unicode SendInput batch. Never use or replace the clipboard."""
    if not value.isprintable() or not value.strip() or len(value) > 240:
        raise ValueError("只允许单行普通文字。")
    data = value.encode("utf-16-le")
    events = []
    for i in range(0, len(data), 2):
        unit = int.from_bytes(data[i : i + 2], "little")
        for flag in (4, 6):  # KEYEVENTF_UNICODE, then UNICODE | KEYUP
            events.append(_Input(1, _Payload(ki=_Keyboard(wScan=unit, dwFlags=flag))))
    _send(events)


def drag(x: int, y: int, x2: int, y2: int, cancelled: Event) -> None:
    _position(x, y)
    hwnd = _foreground()
    if cancelled.is_set():
        return
    _send([_Input(0, _Payload(mi=_Mouse(dwFlags=2)))])
    try:
        previous = x, y
        for index in range(1, 17):
            if cancelled.wait(0.013):
                return
            if _foreground() != hwnd or cursor_position() != previous:
                raise ValueError("窗口或鼠标已改变，停止拖动。")
            previous = round(x + index * (x2 - x) / 16), round(y + index * (y2 - y) / 16)
            if not c.windll.user32.SetCursorPos(*previous):
                raise OSError("无法移动鼠标。")
    finally:
        # IMPORTANT: _send checks for held buttons, so release directly even
        # on Escape, timeout, or an external mouse movement.
        release = _Input(0, _Payload(mi=_Mouse(dwFlags=4)))
        if not c.windll.user32.SendInput(1, c.byref(release), c.sizeof(_Input)):
            raise OSError("未能释放鼠标，请手动松开。")


def site_name(text: str) -> str | None:
    """Allow a single public product name, never paths, file names or personal requests."""
    text = _PREFIX.sub("", text.strip().rstrip("。!"))
    m = re.fullmatch(
        r"(?:打开|访问|进入|open )\s*(.+?)\s*(?:的)?(?:官方网站|网站|官网|主页|首页)?", text, re.IGNORECASE
    )
    if not m:
        return None
    name = m[1].lower().strip()
    if (
        not re.fullmatch(r"[a-z\u4e00-\u9fff][a-z0-9\u4e00-\u9fff -]{1,29}", name)
        or _DEFER.search(name)
        or _COMPOUND.search(name)
        or re.search(
            r"桌面|文件|合同|私|个人|我|他|她|联系人|的|地址|照片|邮箱|资料|公司内部|密码|电话|下载|"
            r"页面|文档|软件|程序|应用|文件夹|点击|打开|发送|输入|删除|转发|网址|窗口|最近|上次|\d{5,}",
            name,
        )
    ):
        return None
    return name


def _alias_key(name: str) -> str:
    # Lookup only. Neither a user phrase nor the spelling of a private name
    # belongs in the on-disk history.
    return hashlib.sha256(name.casefold().replace(" ", "").encode()).hexdigest()


def _alias_value(target: str) -> bool:
    key, sep, host = target.partition(" ")
    return bool(sep and re.fullmatch("[a-f0-9]{64}", key) and _public(host))


def _site(target: str) -> Plan | None:
    name = re.sub(r"(?:官方网站|网页|官网|网站|首页|主页)$", "", target.replace(" ", "").lower())
    host = _SITES.get(name)
    if not host:
        host = re.sub(r"^https://", "", target.lower()).removesuffix("/")
        if not _public(host):
            return None
    return Plan("site", "打开 " + host, host)


def _block() -> Plan:
    return Plan("blocked", "请指定受支持的应用、桌面普通文档或公开网站首页。")


def _rememberable(kind: str, target: str) -> bool:
    if kind == "site":
        return _public(target)
    if kind == "app":
        return target in _APP_ALIASES.values()
    if kind == "key":
        return target in _KEYS
    if kind == "scroll":
        return target in {"360", "-360", "120", "-120"}
    return kind == "folder" and target in _FOLDER_IDS


class Actions:
    """Keep a bounded list of successful canonical targets, never raw prompts."""

    def __init__(self, data_dir: Path):
        self._file = Path(data_dir) / "shortcuts.json"
        self._lock = RLock()
        self._revision = 0
        self.enabled = True
        self._recent: list[tuple[str, str]] = []
        try:
            if self._file.stat().st_size > 65536:
                return
            rows = json.loads(self._file.read_text(encoding="utf-8"))
            if isinstance(rows, list):
                for item in rows[:64]:
                    if (
                        isinstance(item, list)
                        and len(item) == 2
                        and all(isinstance(x, str) for x in item)
                        and (_rememberable(*item) or (item[0] == "alias" and _alias_value(item[1])))
                    ):
                        self._recent.append(tuple(item))
        except (OSError, ValueError, RecursionError):
            pass

    def clear(self) -> None:
        with self._lock:
            self._revision += 1
            self._recent.clear()
            self._file.unlink(missing_ok=True)

    def set_enabled(self, enabled: bool) -> None:
        """The settings store owns this flag. Disabling preserves existing entries."""
        with self._lock:
            self.enabled = bool(enabled)
            self._revision += 1

    @staticmethod
    def _display(row):
        kind, target = row
        if kind == "alias":
            digest, _, host = target.partition(" ")
            label = next((part for part in host.split(".") if _alias_key(part) == digest), "网站别名")
            return "alias", label + " → " + host
        return row

    def entries(self) -> list[tuple[str, str]]:
        with self._lock:
            return list(dict.fromkeys(self._display(row) for row in self._recent))

    def forget(self, kind: str, target: str) -> None:
        with self._lock:
            self._revision += 1
            self._recent = [
                row
                for row in self._recent
                if self._display(row) != (kind, target)
                and not (kind == "site" and row[0] == "alias" and row[1].endswith(" " + target))
            ]
            self._save()

    def _save(self):
        if not self._recent:
            self._file.unlink(missing_ok=True)
            return
        self._file.parent.mkdir(parents=True, exist_ok=True)
        path = None
        try:
            with tempfile.NamedTemporaryFile(
                "w", dir=self._file.parent, encoding="utf-8", prefix=".prism-", delete=False
            ) as stream:
                path = Path(stream.name)
                json.dump(self._recent, stream, ensure_ascii=False)
            path.replace(self._file)
        finally:
            if path is not None:
                path.unlink(missing_ok=True)

    def _remember(self, plan: Plan, revision: int, site_alias: str | None = None) -> None:
        if not _rememberable(plan.kind, plan.target):
            return
        with self._lock:
            if not self.enabled or revision != self._revision:
                return
            additions = [(plan.kind, plan.target)]
            if plan.kind == "site" and site_alias and site_name("打开" + site_alias) == site_alias:
                prefix = _alias_key(site_alias) + " "
                self._recent = [row for row in self._recent if not row[1].startswith(prefix)]
                additions.append(("alias", prefix + plan.target))
            self._recent = (additions + [r for r in self._recent if r not in additions])[:64]
            try:
                self._save()
            except OSError:
                # Failed persistence must never trigger a retry of the OS action.
                pass

    def plan(self, text: str) -> Plan | None:
        """Return only an exact local match or an explicit refusal.

        None means the caller must interpret the **complete** request under
        its ordinary privacy and safety policy. A partial plan is not consent.
        """
        if not isinstance(text, str) or not 1 <= len(text) <= 280:
            return None
        if not text.isprintable():
            return _block()
        s = unicodedata.normalize("NFKC", text).translate(_FORMS)
        s = _PREFIX.sub("", s.strip().rstrip("。!").strip()).strip()
        if re.search(
            r"(?<![a-z])(?:file|http|ftp|javascript|data|mailto|shell|ms-settings):|"
            r"(?<![a-z])[a-z]:[/\\]|\\\\|[a-z0-9._-]+@[a-z0-9._-]+",
            s,
            re.IGNORECASE,
        ):
            return _block()
        if _DEFER.search(s) or _DEFER.search(s.replace(" ", "")):
            return None
        with self._lock:
            recent = list(self._recent) if self.enabled else []
        if s in ("再来一次", "再滚一次", "再滑一次", "再翻一页"):
            for kind, target in recent:
                if kind == "scroll" and s != "再翻一页":
                    return Plan(kind, "再滚动一次", target)
                if kind == "key" and "翻一页" in target and s in ("再翻一页", "再来一次"):
                    return Plan(kind, target, target)
            return Plan("blocked", "暂时没有可重复的滚动记录。")
        if nav := _nav(s.replace(" ", "")):
            return nav
        # A browser followed by one public site is one navigation request.
        m = re.fullmatch(
            r"(?:打开|用|在)(?:我的)?浏览器(?:里|中)?[, ]*(?:然后|再|并)?"
            r"(?:打开|访问|进入)(?:我的)?(.+)",
            s,
        )
        if m and not _COMPOUND.search(m[1]):
            return _site(m[1]) or _block()
        if _COMPOUND.search(s):
            return None
        launch = _OPEN.fullmatch(s)
        target = launch[1].strip() if launch else s
        if not launch:
            if target.lower().startswith(("https://", "www.")):
                return _site(target) or _block()
            if "://" in target or target.startswith("\\"):
                return _block()
            return None
        name = target.lower().replace(" ", "")
        if name in ("上次的应用", "上次打开的应用", "上次的软件", "上次打开的软件", "上次的文件夹"):
            kind = "folder" if name.endswith("文件夹") else "app"
            previous = next((v for k, v in recent if k == kind), None)
            return Plan(kind, "打开" + previous, previous) if previous else Plan("blocked", "暂无对应记录。")
        if name in ("上次的网站", "上次打开的网站", "上次的网页"):
            previous = next((v for k, v in recent if k == "site"), None)
            return (
                Plan("site", "打开 " + previous, previous) if previous else Plan("blocked", "暂无网站记录。")
            )
        if name in ("浏览器", "常用浏览器"):
            app = next((v for k, v in recent if k == "app" and v in _BROWSERS), "浏览器")
            return Plan("app", "打开" + app, app)
        if app := _APP_ALIASES.get(re.sub(r"(?:应用程序|应用|软件|app)$", "", name)):
            return Plan("app", "打开" + app, app)
        folder = name.removesuffix("文件夹")
        folder = {
            "文稿": "文档",
            "文档目录": "文档",
            "下载目录": "下载",
            "downloads": "下载",
            "documents": "文档",
            "desktop": "桌面",
        }.get(folder, folder)
        if folder in _FOLDER_IDS:
            return Plan("folder", "打开" + folder + "文件夹", folder)
        desktop = re.fullmatch(r"桌面(?:上|里)?(?:的)?\s*(?:那个|那份|这份|这张)?\s*(.+)", target)
        if desktop:
            query = desktop[1].strip().strip('“”「」"')
            if re.search(r"打开|访问|点击|移动|转发|后[点开帮]|拷贝|或者|以及|选择", query):
                return None
            try:
                _doc_parts(query)
            except ValueError:
                return _block()
            return Plan("document", "打开桌面文档 " + query, query)
        if Path(target).suffix[1:].lower() in _DOCUMENTS or (
            _TYPED.search(target) and re.search(r"文件|文档|表格|演示文稿|幻灯片", target)
        ):
            if re.search(
                r"下载|文件夹|网盘|云盘|网页|浏览器|微信|聊天|附件|邮件|当前|选中|最近|"
                r"屏幕|窗口|列表|中的|里的|onedrive|dropbox",
                name,
            ):
                return None
            try:
                _doc_parts(target)
            except ValueError:
                return _block()
            return Plan("document", "打开桌面文档 " + target, target)
        if site := _site(target):
            return site
        if alias := site_name(s):
            prefix = _alias_key(alias) + " "
            for kind, value in recent:
                if kind == "alias" and value.startswith(prefix):
                    host = value[len(prefix) :]
                    return Plan("site", "打开 " + host, host)
        if re.search(
            r"[.:/\\@%#?&|~<>*]|\b(?:cmd|powershell|pwsh|regedit|wscript|cscript)\b", target, re.IGNORECASE
        ):
            return _block()
        return None

    def execute(self, plan: Plan, cancelled: Event, *, site_alias: str | None = None, guard=None) -> str:
        """Dispatch once. Only a successful OS request enters local memory."""
        if cancelled.is_set():
            return "已取消"
        with self._lock:
            revision = self._revision
        kind, target, count = plan.kind, plan.target, plan.count
        if kind == "blocked":
            raise ValueError(plan.label)
        if kind == "click":
            raise ValueError("点击需先在界面确认。")
        if type(count) is not int or count < 1 or count > (_MAX_REPEAT if kind == "scroll" else 1):
            raise ValueError("操作次数无效。")
        if not isinstance(target, str) or not (
            _rememberable(kind, target) or (kind == "app" and target == "浏览器") or kind == "document"
        ):
            raise ValueError("不支持的快捷操作。")
        if kind == "app":
            _launch(target)
        elif kind == "site":
            if target not in _SITES.values():
                try:
                    _public_dns(target)
                except OSError:
                    raise ValueError("无法解析网站地址，请核对域名和网络。") from None
            if cancelled.is_set():
                return "已取消"
            if guard:
                guard()
            os.startfile("https://" + target + "/")
        elif kind in ("folder", "document"):
            path = _folder(_FOLDER_IDS["桌面" if kind == "document" else target])
            if kind == "document":
                path = _desktop(path, target)
            if cancelled.is_set():
                return "已取消"
            if guard:
                guard()
            os.startfile(str(path))
        elif kind == "key":
            _press(_KEYS[target])
        elif kind == "scroll":
            hwnd = _foreground()
            point = cursor_position()
            for i in range(count):
                if cancelled.is_set() or (i and cancelled.wait(0.65)):
                    return f"已停止，滚动了 {i} 次"
                if guard:
                    guard()
                if _foreground() != hwnd or cursor_position() != point:
                    return f"窗口或鼠标位置已改变，滚动了 {i} 次后停止"
                scroll_at(*point, int(target))
        if not cancelled.is_set():
            self._remember(plan, revision, site_alias)
        if kind == "scroll":
            return f"已滚动 {count} 次"
        return "已执行 · " + plan.label
