"""User-triggered actions in the Advanced window."""

from __future__ import annotations

import sys
import tkinter as tk

from . import updates, welcome


def build(advanced, p):
    a = advanced
    a.label(p, "Prism   /   Windows x64   ·   " + updates.VERSION, "#69e6ff", 13, True).pack(anchor="w")
    a.note(p, "本机语音与桌面控制。首次使用引导包含六步说明和一次模拟预演。")
    a.button(p, "重看使用引导", lambda: welcome.start(a.host, force=True)).pack(anchor="w", pady=5)
    a.label(p, "启动", size=12, bold=True).pack(anchor="w", pady=(12, 5))
    try:
        enabled = updates.login_enabled()
    except OSError:
        enabled = False
    login = tk.BooleanVar(master=p, value=enabled)

    def toggle():
        wanted = login.get()
        try:
            updates.set_login(wanted)
            a.status.set("已启用登录启动。" if wanted else "已关闭登录启动。")
        except (ValueError, OSError) as exc:
            login.set(not wanted)
            a.status.set(str(exc) if isinstance(exc, ValueError) else "无法修改登录启动，请检查本机权限。")

    toggle_box = a.check(p, "登录 Windows 时启动 Prism", login, toggle)
    if sys.platform != "win32":
        toggle_box.configure(state="disabled")
    a.note(p, "仅更改当前用户的启动项，立即生效。移动程序前请先关闭此项。")
    a.label(p, "版本更新", size=12, bold=True).pack(anchor="w", pady=(12, 5))
    a.check(p, "每日检查一次新版本", "daily")
    a.note(p, "保存后生效。仅向 GitHub 查询本项目的公开版本号。不会自动下载或运行安装程序。")
    row = a.row(p)
    status = a.label(p, "可随时手动检查。", "#69e6ff")
    status.pack(anchor="w", pady=(6, 0))

    def done(number, newer):
        if not a.win.winfo_exists():
            return
        button.configure(state="normal")
        text = (
            "检查失败，请稍后重试。"
            if not number
            else (f"发现新版 {number}，可打开发布页查看。" if newer else "当前版本已是最新。")
        )
        status.configure(text=text)

    def request():
        button.configure(state="disabled")
        status.configure(text="正在检查版本…")
        updates.check(a.host, done)

    def open_page():
        if not updates.open_release():
            status.configure(text="无法启动浏览器。")

    button = a.button(row, "检查更新", request)
    button.pack(side="left")
    a.button(row, "打开 GitHub 发布页", open_page).pack(side="left", padx=10)
