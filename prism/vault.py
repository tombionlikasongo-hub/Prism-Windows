"""Per-Windows-user DPAPI. Never fall back to plaintext."""

from __future__ import annotations
import ctypes as C
from ctypes import wintypes as W
import os


class Blob(C.Structure):
    _fields_ = [("size", W.DWORD), ("data", C.c_void_p)]


def _transform(raw: bytes, encrypt: bool) -> bytes:
    if os.name != "nt" or not raw or len(raw) > 1024 * 1024:
        raise ValueError("无法使用 Windows 用户数据保护。")
    crypt = C.WinDLL("crypt32", use_last_error=True)
    kernel = C.WinDLL("kernel32", use_last_error=True)
    fn = crypt.CryptProtectData if encrypt else crypt.CryptUnprotectData
    fn.argtypes = [
        C.POINTER(Blob),
        C.c_void_p,
        C.c_void_p,
        C.c_void_p,
        C.c_void_p,
        W.DWORD,
        C.POINTER(Blob),
    ]
    fn.restype = W.BOOL
    kernel.LocalFree.argtypes = [C.c_void_p]
    kernel.LocalFree.restype = C.c_void_p
    buf = C.create_string_buffer(raw)
    source, dest = Blob(len(raw), C.addressof(buf)), Blob()
    try:
        if not fn(C.byref(source), None, None, None, None, 1, C.byref(dest)):
            raise OSError("无法读取或保护此用户的数据，请重新设置。")
        return C.string_at(dest.data, dest.size)
    finally:
        C.memset(C.addressof(buf), 0, len(buf))
        if dest.data:
            C.memset(dest.data, 0, dest.size)
            kernel.LocalFree(dest.data)


def protect(data: bytes) -> bytes:
    return _transform(data, True)


def unprotect(data: bytes) -> bytes:
    return _transform(data, False)


class Vault:
    """One user-provided credential. No environment, registry or embedded defaults."""

    def __init__(self, folder):
        self.path = folder / "deepseek.dat"

    @staticmethod
    def _validate(value):
        if (
            not isinstance(value, str)
            or not 15 <= len(value) <= 256
            or any(not 33 <= ord(c) <= 126 for c in value)
        ):
            raise ValueError("请检查 DeepSeek API 密钥格式。")
        from .providers import check_key

        return check_key("deepseek", value)

    def save(self, value):
        import tempfile
        from pathlib import Path

        value = self._validate(value.strip())
        sealed = protect(value.encode("ascii"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as f:
            temp = Path(f.name)
            try:
                f.write(sealed)
                f.flush()
            except OSError:
                f.close()
                temp.unlink(missing_ok=True)
                raise
        try:
            os.replace(temp, self.path)
        finally:
            temp.unlink(missing_ok=True)

    def read(self):
        if not self.path.is_file():
            raise ValueError("请先在设置中保存自己的 DeepSeek API 密钥。")
        try:
            if self.path.stat().st_size > 8192:
                raise ValueError()
            return self._validate(unprotect(self.path.read_bytes()).decode("ascii"))
        except (OSError, ValueError):
            raise ValueError("无法解锁本机密钥，请在设置中重新保存。") from None

    def delete(self):
        self.path.unlink(missing_ok=True)
