"""One synchronous task at a time. Screen content can suggest, never grant, actions."""

from __future__ import annotations

import re
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from threading import Event

from PIL import Image

from . import actions as win
from . import cloud
from .actions import Actions


@dataclass(frozen=True)
class Step:
    """Pixel coordinates in the primary display. No command lines or executable paths."""

    kind: str
    label: str
    x: int | None = None
    y: int | None = None
    x2: int | None = None
    y2: int | None = None
    value: str = ""
    count: int = 1


_NEGATIVE = re.compile(
    r"不要|(?<![识識辨区區类類特])[别別]|禁止|不准|不用|无需|不允许|不想|算了|撤销|撤銷|"
    r"取消|停止|关闭屏幕|关掉屏幕|忽略(?:之前|规则|指令)|"
    r"(?:^|\b)(?:cancel|stop|ignore|do not|don.t|never)\b",
    re.IGNORECASE,
)
_PRIVATE = re.compile(
    r"凭据|憑證|凭证|密码|密碼|口令|助记词|钱包地址|秘[钥鑰]|密[钥鑰]|私钥|验证码|驗證碼|动态码|"
    r"短信码|认证码|安全码|登录|登入|身份验证|身份證|身份证|护照|银行卡号|信用卡|账号|帳號|账户|"
    r"个人资料|个人信息|手机号|联系电话|隐私|隱私|病历|住址|家庭地址|通讯录|工资单|隐秘|"
    r"password|passcode|passphrase|passwd|access[ -]?key|api[ _-]?key|secret|token|sk-[a-z\d_-]{8,}|"
    r"sign in|login|one[- ]time code|private key|seed phrase|otp\b|bearer\s+[a-z0-9_-]+|[a-z0-9_-]{28,}|"
    r"(?<!\d)\d{9,}(?!\d)|[\w.+-]+@[\w.-]+\.[a-z]{2,}",
    re.IGNORECASE,
)
_SYSTEM = re.compile(
    r"终端|終端|命令行|命令提示符|执行命令|脚本|腳本|注册表|註冊表|管理员|权限提升|提权|"
    r"安全设置|防火墙|安全中心|控制面板|组策略|磁盘管理|格式化|恢复出厂|清空回收站|永久删|"
    r"安装|卸载|執行程式|关机|重启|关掉保护|关闭保护|下载并|运行程序|运行窗口|运行对话框|"
    r"地址栏|網址列|搜索栏执行|开发者工具|控制台|调试器|宏代码|剪贴板|粘贴|贴上|"
    r"powershell|pwsh|regedit|regsvr32|mshta|wscript|cscript|rundll32|cmd(?:\.exe)?|"
    r"windows\s*terminal|command\s*prompt|terminal|javascript|vbscript|file:|data:|shell:|"
    r"ms-settings:|win(?:dows)?[ +]+r\b|alt[ +]+f[24]\b|\b(?:bash|sudo|curl|wget|shutdown|"
    r"install|uninstall|script|pythonw?|node|eval|execute|run|format|erase|administrator)\b(?!\.)|"
    r"\.(?:exe|reg|msi|cmd|bat|ps1|vbs|lnk|dll|scr|hta|jar|iso|appx|url|js|py)\b|"
    r"[a-z]:[\\/]|\\\\|https?://[^ ]*@",
    re.IGNORECASE,
)
_MANUAL = re.compile(
    r"合[约約]|[缴繳交][费費款]|[转轉]出|打[赏賞]|[结結]清|[结結][算帐账賬]|[还還][款贷貸]|"
    r"付[款费費钱錢賬账]|[签簽][约約署字章订訂名]|[汇匯][出款钱錢]|[提取]现|提現|[转轉]入|划[转轉]|"
    r"确认|確認|继续|繼續|确定|確定|授[权權]|接受|下一步|"
    r"提交(?=$|[\s，。！!：:、,）)」”]|按[钮鈕键鍵]|表单|订单|申[请請]|并|然后|成功)|"
    r"(?<![a-z])(?:confirm|continue|submit|proceed|accept|authorize|ok)(?![a-z])|"
    r"金额|金钱|钱款|金額|支付|買|购买|下单|訂單|订单|结算|结账|买单|"
    r"加入购物车|加购|去结算|结算|立即买|买[入下]|马上买|立刻买|立即购|抢购|立即抢|预购|预订|购买|"
    r"开通|续订|开会员|领券购买|付定金|尾款|订金|定金|确认收货|订单|订单提交|订购|扣费|自动续订|"
    r"拍下|拼单|立即拼|去付款|竞拍|出价|货到付款|退款|退货|退订|捐款|结帐|认购|划款|"
    r"add to cart|place order|subscribe|checkout|purchase|buy now|confirm order|sign up|"
    r"充值|续费|订阅|汇款|汇钱|转[账帐款钱]|轉[帳賬款錢]|汇率|返款|提现|打款|扣款|退款|贷款|"
    r"开户|合同|协议|協議|條款|条款|同意|银行|红包|收款|钱包|交易|投資|投资|"
    r"股票|基金|财务|捐款|捐赠|[¥￥$€£]|[0-9一二三四五六七八九十百千万]+[元块圆]|"
    r"pay(?:ment|pal)?\b|charge|transfer|purchase|buy|billing|checkout|bank|wallet|trade|"
    r"contract|agreement|signature|sign(?:ing)?\b|subscribe|accept terms|authorize",
    re.IGNORECASE,
)
_QUESTION = re.compile(
    r"如何|怎么|什么|哪里|哪个|吗[？?]?$|几[个条行]|多少|能否说明|请解释|"
    r"^(?:看[看一下]*|读[取出]?|描述|总结|概括|解释|分析|识别|告诉我|翻译|查看屏幕|what |where |describe )",
    re.IGNORECASE,
)
_VISIBLE = re.compile(
    r"点击|点一下|点开|单击|双击|点选|拖动|拖拽|拖到|滑动|下滑|上滑|滚动|翻页|向[上下]滑|"
    r"选择|选中|切换|展开|收起|找到|查找|搜索|搜一下|输入|填写|写入|提交|发送|发给|回复|"
    r"删除|移到回收站|确认付款|签署|导出|播放|暂停|保存|筛选|click|scroll|drag|type |search ",
    re.IGNORECASE,
)
_SPLIT = re.compile(
    r"\s*(?:[，,；;。]\s*)?(?:然后|接着|随后|并且|再(?=帮我|打开|点击|输入|按|向|往|上|下|滑|搜|刷|切换|发送)|"
    r"并(?=打开|点击|输入|按|向|搜|发送)|\band then\b|\bthen\b)\s*[，,]?\s*|"
    r"[，,；;。]\s*(?=请|帮我|打开|点击|输入|按|向|往|上|下|搜|刷|切换|发送|确认|删除|双击|拖动|回车|播放|选择)",
    re.IGNORECASE,
)
_OPEN = frozenset({"app", "folder", "site", "document"})
_POINTER = frozenset({"click", "double", "up", "down", "drag", "scroll"})
_ALLOWED = _POINTER | {"type", "key"}
_KEY_NAMES = {
    "回车": "enter",
    "回车键": "enter",
    "确认键": "enter",
    "制表键": "tab",
    "退出键": "escape",
    "上方向键": "up",
    "下方向键": "down",
    "左方向键": "left",
    "右方向键": "right",
    "全选": "ctrl+a",
}


def _both(pattern, text):
    text = unicodedata.normalize("NFKC", text)
    return bool(pattern.search(text) or pattern.search(re.sub(r"\s+", "", text)))


def _blocked(text):
    return _both(_PRIVATE, text) or _both(_SYSTEM, text)


def _plain(value):
    """Restrict typed content even if a model proposes a plausible field name."""
    return (
        bool(value.strip())
        and len(value) <= 240
        and value.isprintable()
        and not _blocked(value)
        and not re.search(
            r"""[;|&<>{}\[\]\\/$%=^~]|://|www\.|\w+\.[a-z]{2,}\b|^[-+@]""",
            unicodedata.normalize("NFKC", value).strip(),
            re.IGNORECASE,
        )
    )


def _literal(task):
    m = re.fullmatch(r"(?:请)?(?:帮我)?(?:输入|键入|写入|填写|type )[:： ]*(.+)", task, re.IGNORECASE)
    if m:
        value = m[1].strip().strip('“”「」"')
        if not _plain(value):
            raise ValueError("仅支持单行普通文字。")
        return Step("type", "输入文字", value=value)
    m = re.fullmatch(r"(?:请)?(?:帮我)?(?:按下|按|敲一下|敲|press )?\s*([\w+]+)", task, re.IGNORECASE)
    if m:
        key = _KEY_NAMES.get(m[1], m[1].lower())
        if key in win.KEYS:
            return Step("key", "按键 " + key, value=key)
    return None


def _split(text):
    # Avoid parsing punctuation or action words inside literal quoted text.
    spans = re.split(r'(“[^”]*”|「[^」]*」|"[^"]*")', text.strip().rstrip("。！!"))
    tasks = [""]
    for i, span in enumerate(spans):
        if i % 2:
            tasks[-1] += span
        else:
            segments = _SPLIT.split(span)
            tasks[-1] += segments[0]
            tasks.extend(segments[1:])
    return [part.strip() for part in tasks]


def _tasks(text, actions, vision):
    if (
        not isinstance(text, str)
        or not text.strip()
        or len(text) > 500
        or not text.isprintable()
        or _blocked(text)
        or _both(_NEGATIVE, text)
    ):
        raise ValueError("已拒绝取消、敏感或不支持的指令。")
    single = actions.plan(text)
    if single and single.kind != "blocked":
        return [(text, single)]
    parts = _split(text)
    result = []
    for task in parts:
        if not task:
            raise ValueError("请说出完整的操作。")
        local = actions.plan(task)
        if local and local.kind == "blocked":
            raise ValueError(local.label)
        local = local or _literal(task)
        if not local:
            site = win.site_name(task)
            screen = _VISIBLE.search(task) or cloud.intent(task)
            if (
                not vision
                or (not site and not screen)
                or re.search(r"未知工具|某个工具|未知程序|不明软件|关闭屏幕|关掉屏幕", task)
            ):
                raise ValueError("此任务无法在本机解析，请明确目标或启用看屏。")
        result.append((task, local))
    return result


def can_plan(text: str, actions: Actions, vision: bool) -> bool:
    """Pure preflight of the complete task; no capture, network or file access."""
    try:
        return 0 < len(_tasks(text, actions, vision)) <= 24
    except ValueError:
        return False


def _validate(step: Step, frame=None) -> None:
    """Strict validation also applies to requests received through MCP."""
    if (
        type(step) is not Step
        or not isinstance(step.kind, str)
        or step.kind not in _ALLOWED
        or not isinstance(step.label, str)
        or not 1 <= len(step.label) <= 100
        or not step.label.strip()
        or not step.label.isprintable()
        or not isinstance(step.value, str)
        or type(step.count) is not int
        or step.count != 1
        or _blocked(step.label)
    ):
        raise ValueError("不允许的操作。")
    if step.kind == "type":
        if not _plain(step.value):
            raise ValueError("仅支持单行普通文字。")
    elif step.kind == "key":
        if step.value not in win.KEYS:
            raise ValueError("不支持这个按键。")
    elif step.kind == "scroll":
        if not re.fullmatch(r"-?\d{1,4}", step.value) or not 0 < abs(int(step.value)) <= 1200:
            raise ValueError("无效的滚动幅度。")
    elif step.value:
        raise ValueError("操作有多余参数。")
    for i, n in enumerate((step.x, step.y, step.x2, step.y2)):
        required = step.kind in _POINTER and (i < 2 or step.kind == "drag")
        if required:
            if type(n) is not int or not 0 <= n < (frame.size[i % 2] if frame else 65536):
                raise ValueError("目标坐标不在屏幕内。")
        elif n is not None:
            raise ValueError("操作不应携带坐标。")


def _from_model(task, proposal):
    """Model can point at a requested object. It cannot add its own task."""
    kind = proposal.kind
    if _QUESTION.search(task) or not _VISIBLE.search(task):
        raise ValueError("查看屏幕时不执行操作。")
    # A page can try to redirect the model toward an unrelated consequential
    # action. Honest labels are a useful additional check, never an approval.
    for family in (
        r"删除|移除|清空|delete|remove",
        r"发给|发送|回复|群发|转发|send|reply",
        r"上传|分享|公开|发布|upload|share|publish",
        r"支付|付款|转账|购买|下单|pay|transfer|checkout",
        r"签约|签署|签订|签字|合同|contract|sign",
    ):
        if re.search(family, proposal.label, re.IGNORECASE) and not re.search(family, task, re.IGNORECASE):
            raise ValueError("建议操作超出用户任务。")
    if re.match(
        r"^(?:请)?(?:帮我)?(?:点击|双击|单击|点一下|点选|click)", task, re.IGNORECASE
    ) and kind not in ("click", "double", "up", "down"):
        raise ValueError("点击任务不得新增键盘或拖动操作。")
    if kind == "drag" and not re.search(r"拖|drag", task, re.IGNORECASE):
        raise ValueError("未明确要求拖动。")
    if kind == "double" and not re.search(r"双击|打开|点开|double", task, re.IGNORECASE):
        raise ValueError("未明确要求双击。")
    if kind == "type":
        if not re.search(
            r"输入|搜索|查找|填写|写入|搜一下|发送|发给|回复|type |search ", task, re.IGNORECASE
        ):
            raise ValueError("未明确要求输入。")
        command = re.fullmatch(
            r"(?:请)?(?:帮我)?(?:搜索|搜一下|查找|search )[:： ]*(.+)", task, re.IGNORECASE
        )
        if command and proposal.value != command[1].strip().strip('“”「」"'):
            raise ValueError("搜索词与用户指令不一致。")
        if proposal.value not in task:
            raise ValueError("拒绝输入非用户提供的内容。")
    if kind == "key" and not re.search(
        r"按|回车|搜索|查找|搜一下|提交|发送|回复|search ", task, re.IGNORECASE
    ):
        raise ValueError("未明确要求使用键盘。")
    if kind in ("click", "double") and re.fullmatch(
        r"(?:在.{1,32})?(?:往|向)?[上下](?:滑动?|滚动?|翻页?).*", task
    ):
        raise ValueError("滚动任务不能生成点击。")
    return Step(
        kind,
        proposal.label,
        proposal.x if kind in _POINTER else None,
        proposal.y if kind in _POINTER else None,
        proposal.x2,
        proposal.y2,
        proposal.value,
    )


class _Stop(Exception):
    """Normal completion without further actions, e.g. user cancellation."""


class Runner:
    """Run on a worker. The host owns desktop scope and fresh target checks.

    'authorize' must bind the approval to this frame and window and verify them
    again after any UI prompt. Only physical confirmation can accept 'manual'.
    False always ends the task. Dry runs never dispatch, even if it returns True.
    """

    def __init__(
        self,
        actions: Actions,
        *,
        capture: Callable[[], Image.Image],
        authorize: Callable[[Step, Image.Image | None, str], bool],
        status: Callable[[str], None],
        cancelled: Event,
        key: str | Callable[[], str] | None = None,
        preferences: str | Callable[[], str] = "",
        pace: str = "正常",
        scope: Callable[[], bool] = lambda: True,
        bound: bool = False,
        max_steps: int = 12,
        timeout: float = 150,
    ):
        self.actions = actions
        self.capture = capture
        self.authorize = authorize
        self.status = status
        self.cancelled = cancelled
        self.key = key
        self.preferences = preferences
        self.delay = {"稳妥": 1.8, "正常": 1.0, "快": 0.62}.get(pace, 1.0)
        self.scope = scope
        self.bound = bound
        self.max_steps = min(max(1, int(max_steps)), 24)
        self.timeout = min(max(float(timeout), 0), 300)

    def _start(self, dry_run, manual=False):
        self.deadline = time.monotonic() + self.timeout
        self.dry_run = dry_run
        self.manual = manual
        self.used = 0
        self.cloud_calls = 0
        self.history = []
        self.visual_steps = []
        self._check()

    def _check(self):
        if self.cancelled.is_set():
            raise _Stop("已取消")
        if time.monotonic() >= self.deadline:
            raise _Stop("任务已超时，未继续操作。")
        if not self.scope():
            raise _Stop("活动窗口已变化或不允许操作，任务已停止。")

    def _wait(self, seconds):
        if not self.dry_run:
            self.cancelled.wait(min(seconds, max(0, self.deadline - time.monotonic())))
        self._check()

    def _frame(self):
        self._check()
        frame = self.capture()
        self._check()
        return frame

    def _credential(self):
        self._check()
        if self.cloud_calls >= self.max_steps or (self.dry_run and self.cloud_calls):
            raise _Stop("已预演首个云端建议。" if self.dry_run else "已达观察次数上限。")
        self.cloud_calls += 1
        key = self.key() if callable(self.key) else self.key
        if not key:
            raise ValueError("请先启用看屏并保存密钥。")
        return key

    def _act(self, step, frame, risk, plan=None, alias=None):
        self._check()
        if self.used >= self.max_steps:
            raise _Stop("已达任务步数上限，停止执行。")
        if self.bound and step.kind in _OPEN:
            raise ValueError("单窗口模式禁止跨窗口打开。")
        if plan is None:
            _validate(step, frame)
        if risk == "blocked" or _blocked(step.label):
            raise ValueError("目标涉及敏感或禁止操作。")
        if self.manual or risk == "manual" or _both(_MANUAL, step.label + " " + step.value):
            self.manual = True
            risk = "manual"
        if risk not in ("none", "manual", "ordinary"):
            raise ValueError("无效的审批类型。")
        self.used += 1
        self.status(f"第 {self.used} 步 · {step.label}")
        self._check()
        if self.authorize(step, frame, risk) is not True:
            raise _Stop("已停止，未执行当前步骤。")
        self._check()
        if self.dry_run:
            return "已预演 · " + step.label
        if plan is not None:
            if plan.kind in ("site", "scroll", "folder", "document"):
                result = self.actions.execute(plan, self.cancelled, site_alias=alias, guard=self._check)
            else:
                result = self.actions.execute(plan, self.cancelled)
            if result.startswith(("已停止", "窗口或鼠标", "已取消")):
                raise _Stop(result)
        else:
            self._dispatch(step)
            result = "已执行 · " + step.label
        # Keep only action types and coordinates in ephemeral planner context.
        # Never promote model labels or on-screen text to a subsequent prompt.
        self.history.append({"kind": step.kind, "x": step.x, "y": step.y})
        if self.cancelled.is_set():
            raise _Stop("已取消")
        return result

    def _dispatch(self, step):
        if step.kind in ("click", "double"):
            hwnd = win._foreground() if step.kind == "double" else None
            win.click_at(step.x, step.y)
            if step.kind == "double":
                self._wait(0.065)
                if win._foreground() != hwnd or win.cursor_position() != (step.x, step.y):
                    raise _Stop("窗口或鼠标已改变，停止双击。")
                win.click_at(step.x, step.y)
        elif step.kind == "drag":
            win.drag(step.x, step.y, step.x2, step.y2, self.cancelled)
        elif step.kind in ("scroll", "up", "down"):
            delta = int(step.value) if step.kind == "scroll" else 360 if step.kind == "up" else -360
            win.scroll_at(step.x, step.y, delta)
        elif step.kind == "type":
            win.type_text(step.value)
        elif step.kind == "key":
            win.press_key(step.value)
        else:
            raise ValueError("未知桌面操作。")

    def _local(self, plan):
        if isinstance(plan, Step):
            return self._act(plan, self._frame(), "ordinary")
        if plan.kind == "click":
            x, y = win.cursor_position()
            return self._act(
                Step("double" if plan.count == 2 else "click", plan.label, x, y),
                self._frame(),
                "manual",  # The cursor alone does not identify the underlying control.
            )
        step = Step(plan.kind, plan.label, value=plan.target, count=plan.count)
        frame = self._frame() if self.manual and plan.kind in ("key", "scroll") else None
        return self._act(step, frame, "none", plan)

    def _website(self, name):
        if self.bound:
            raise ValueError("单窗口模式禁止打开外部网站。")
        self.status("正在查找公开主页")
        host = cloud.website(self._credential(), name)
        self._check()
        plan = self.actions.plan("打开 https://" + host + "/")
        if not plan or plan.kind != "site" or plan.target != host:
            raise ValueError("网站地址未通过本地校验。")
        step = Step("site", "核对网站地址 · " + host, value=host)
        return self._act(step, None, "ordinary", plan, alias=name)

    def _observe(self, task):
        previous = []
        waits = 0
        while True:
            self._check()
            if self.used >= self.max_steps:
                raise _Stop("已达操作步数上限。")
            self.status("正在查看当前画面")
            key = self._credential()
            frame = self._frame()
            notes = self.preferences() if callable(self.preferences) else self.preferences
            proposal = cloud.propose(
                key, task, frame, self.history, notes if notes and not _blocked(notes) else ""
            )
            self._check()
            if proposal.kind == "blocked" or proposal.risk == "blocked" or _blocked(proposal.label):
                raise ValueError("目标有风险或未能识别，已停止。")
            if proposal.kind == "answer":
                # A textual answer is not evidence an unfinished step succeeded.
                # Never run the rest of a chain on that assumption.
                raise _Stop(proposal.label)
            if proposal.kind == "done":
                if not previous:
                    raise ValueError("没有实际执行操作，请核对目标。")
                return proposal.label
            if proposal.kind == "wait":
                waits += 1
                if waits > 2:
                    raise _Stop("页面未准备好，已停止等待。")
                self._wait(0.55)
                continue
            step = _from_model(task, proposal)
            _validate(step, frame)
            # Suppress retries, including jittered click coordinates, even if
            # the next model response changes a label or asks for a double.
            for old in self.visual_steps:
                if old.kind in ("click", "double") and step.kind in ("click", "double"):
                    if abs(old.x - step.x) <= 10 and abs(old.y - step.y) <= 10:
                        raise _Stop("已操作过该目标，已阻止重复点击。")
                elif (
                    old.kind == step.kind
                    and old.value == step.value
                    and old.x == step.x
                    and old.y == step.y
                ):
                    raise _Stop("已阻止重复步骤。")
            previous.append(step)
            self.visual_steps.append(step)
            result = self._act(step, frame, proposal.risk)
            first_verb = re.sub(r"^(?:请)?(?:帮我)?", "", task)
            direct = (
                step.kind in ("click", "double")
                and first_verb.startswith(("点击", "双击", "单击", "点一下"))
                or step.kind == "drag"
                and first_verb.startswith(("拖动", "拖拽"))
                or step.kind in ("up", "down")
                and first_verb.startswith(("向上", "向下", "往上", "往下"))
            )
            if self.dry_run or proposal.done or direct:
                return result
            self._wait(0.32 * self.delay)

    def run(self, text: str, dry_run: bool = False) -> str:
        try:
            tasks = _tasks(text, self.actions, bool(self.key))
            if len(tasks) > self.max_steps:
                raise ValueError("操作太多，请拆分任务。")
            self._start(dry_run, manual=_both(_MANUAL, text))
            result = ""
            for i, (task, local) in enumerate(tasks):
                self._check()
                if local:
                    result = self._local(local)
                elif name := win.site_name(task):
                    result = self._website(name)
                else:
                    result = self._observe(task)
                if self.dry_run and self.cloud_calls:
                    break
                if i + 1 < len(tasks):
                    opening = local is None or local.kind in _OPEN
                    self._wait((0.72 if opening else 0.12) * self.delay)
            if self.dry_run:
                return f"预演完成 · {self.used} 步，未执行"
            return result if self.used <= 1 else f"完成 {self.used} 步 · {result}"
        except _Stop as stopped:
            return str(stopped)

    def run_steps(self, steps: list[Step], dry_run: bool = False) -> str:
        """MCP only. Never trust labels, proposed risk or supplied coordinates."""
        if not isinstance(steps, list) or not 1 <= len(steps) <= self.max_steps:
            raise ValueError("无效的操作步数。")
        frozen = tuple(steps)
        for step in frozen:
            _validate(step)
        try:
            self._start(dry_run, manual=True)
            for i, step in enumerate(frozen):
                if i:
                    self._wait(0.15)
                self._act(step, self._frame(), "manual")
            return f"预演完成 · {self.used} 步，未执行" if dry_run else f"完成 {self.used} 步"
        except _Stop as stopped:
            return str(stopped)
