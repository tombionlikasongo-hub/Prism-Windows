"""Advanced settings page. Key changes are immediate, service selection is staged."""

from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import messagebox

from . import providers


def build(advanced, p):
    host = advanced.host
    provider, model = advanced.vars["provider"], advanced.vars["model"]
    choices = {spec.title: code for code, spec in providers.SERVICES.items()}
    display = tk.StringVar(master=p, value=providers.name(provider.get()))
    chooser = advanced.combo(p, "视觉服务", display, choices)
    advanced.entry(p, "模型名称", "model")
    hint = advanced.label(p, "", "#69e6ff", 9)
    hint.pack(anchor="w", fill="x", pady=(2, 10))
    info = advanced.label(p, "", "#9cb5cf", 9)
    info.pack(anchor="w", fill="x", pady=4)
    controls = tk.Frame(p, bg=p["bg"])
    row = advanced.row(controls)
    title = advanced.label(row, "", width=15)
    title.pack(side="left")
    secret = tk.Entry(
        row,
        font=advanced.font,
        show="●",
        exportselection=False,
        bg="#19314f",
        fg="#eef7ff",
        insertbackground="#69e6ff",
        relief="flat",
        bd=6,
    )
    secret.pack(side="left", fill="x", expand=True)
    for event in ("<<Copy>>", "<<Cut>>"):
        secret.bind(event, lambda _: "break")
    buttons = advanced.row(controls)
    state = advanced.label(buttons, "", "#9cb5cf", 9)
    state.pack(side="left")
    advanced.note(controls, "密钥按服务分开加密保存在此 Windows 账户下。保存或删除密钥立即生效。")
    advanced.note(p, "选择服务后点「保存并返回」，再手动开启看屏。切换服务时请核对模型名称和数据接收方。")

    def refresh():
        code = provider.get()
        spec = providers.SERVICES[code]
        secret.delete(0, "end")
        hint.configure(text="留空使用 " + spec.model if spec.model else "请填写该服务中已开通的视觉模型 ID。")
        controls.pack_forget()
        if code == "chatgpt":
            hint.configure(text="模型可留空，使用 Codex CLI 的默认模型。")
            info.configure(
                text="使用本机已登录 ChatGPT 的官方 codex.exe 和本机 Codex 设置。"
                "请先自行完成 ChatGPT 登录。手动开启看屏后，必要的任务文字和截图将发送给 OpenAI，消耗套餐额度。"
                "Prism 不读取认证文件。仅接受支持临时会话、禁用工具且签名验证通过的版本。验证失败会停止，不会改用 API 密钥。"
            )
            return
        if code == "ollama":
            info.configure(
                text="请自行安装 Ollama，启动本机服务并下载支持看图的 GGUF 模型。"
                "只连接 127.0.0.1:11434，不使用密钥，不允许云模型。"
            )
            return
        text = f"开启后，任务需要的文字和画面会发送到 {spec.host}。"
        if code == "deepseek":
            text += "请在主面板中管理 DeepSeek 密钥和余额。"
        else:
            if code == "openrouter":
                text += "OpenRouter 会将请求路由给模型服务商。"
            title.configure(text=spec.title + " 密钥")
            state.configure(
                text="已加密保存"
                if isinstance(host.data, Path) and providers.ready(host.data, code)
                else "未保存"
            )
            controls.pack(fill="x", pady=6)
        info.configure(text=text)

    def change(_event):
        code = choices[display.get()]
        if provider.get() != code:
            provider.set(code)
            model.set("")
        refresh()

    def update(remove):
        code = provider.get()
        if code in ("deepseek", "ollama", "chatgpt") or display.get() != providers.name(code):
            return
        verb = "删除" if remove else "保存"
        if not messagebox.askyesno("Prism", f"确认{verb} {display.get()} 的本机密钥？", parent=advanced.win):
            return
        try:
            if remove:
                providers.delete(host.data, code)
            else:
                providers.save(host.data, code, secret.get())
        except (OSError, ValueError):
            advanced.status.set("无法更改密钥，请核对服务、密钥格式和本机权限。")
            return
        finally:
            secret.delete(0, "end")
        host.vision = False
        host.post("vision", False)
        advanced.status.set("已" + verb + "密钥。看屏已关闭。")
        refresh()

    advanced.button(buttons, "保存密钥", lambda: update(False), "#1863db").pack(side="right")
    advanced.button(buttons, "删除", lambda: update(True)).pack(side="right", padx=8)
    chooser.bind("<<ComboboxSelected>>", change)
    refresh()
