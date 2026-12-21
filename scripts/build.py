"""Build and smoke-test the offline Windows x64 release. Run from the repository root."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import sysconfig
from importlib.metadata import distribution
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "dist" / "Prism"
RUNTIME = APP / "_internal"
PORTAUDIO = Path("_sounddevice_data/portaudio-binaries/libportaudio64bit.dll")
SHERPA = Path("sherpa_onnx/lib")
OUT = ROOT / "out"


def copy(source: Path, destination: Path) -> None:
    if not source.is_file() or source.is_symlink():
        raise FileNotFoundError(source)
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, destination)


def notices() -> None:
    base = Path(sys.base_prefix)
    dest = APP / "LICENSES"
    for path in (ROOT / "LICENSES").glob("*.txt"):
        copy(path, dest / path.name)
    copy(base / "LICENSE.txt", dest / "Python.txt")
    for library in ("tcl", "tk"):
        terms = sorted((base / "tcl").glob(f"{library}[0-9]*/license.terms"))
        # The official Windows tool cache may omit Tcl/Tk license.terms.
        # Versioned copies from the upstream 8.6.15 sources are included.
        if not terms and not (dest / f"{library}-8.6.15.txt").is_file():
            raise FileNotFoundError(f"Missing {library} notice")
        for path in terms:
            copy(path, dest / (path.parent.name + ".txt"))

    for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines():
        pin = line.partition("#")[0].strip()
        if not pin:
            continue
        name, version = pin.split("==")
        wheel = distribution(name)
        if wheel.version != version:
            raise RuntimeError(f"Expected {pin}, found {wheel.version}")
        folder = dest / "wheels" / f"{name}-{version}"
        found = False
        for path in wheel.files or ():
            if path.is_absolute() or ".." in path.parts:
                continue
            if "licenses" in path.parts or path.name.lower().startswith(
                ("license", "licence", "copying", "copyright", "notice")
            ):
                copy(Path(wheel.locate_file(path)), folder / path)
                found = True
        if not found:
            # The shared-libraries wheel declares Apache-2.0 in METADATA but
            # ships no license file. The bindings include the same license.
            if (
                name == "sherpa-onnx-core"
                and wheel.metadata.get("License") == "Apache-2.0"
            ):
                copy(ROOT / "LICENSES/Apache-2.0.txt", folder / "Apache-2.0.txt")
            elif name == "pyserial":
                copy(ROOT / "LICENSES/pyserial.txt", folder / "pyserial.txt")
            else:
                raise FileNotFoundError(f"No license for {pin}")


def freeze() -> None:
    audio = Path(distribution("sounddevice").locate_file(PORTAUDIO))
    lib = Path(distribution("sherpa-onnx").locate_file(SHERPA))
    dlls = sorted(lib.glob("*.dll"))
    extensions = sorted(lib.glob("*.pyd"))
    if (
        len(dlls) != 3
        or len(extensions) != 1
        or not (lib / "onnxruntime.dll").is_file()
    ):
        raise RuntimeError(f"Incomplete sherpa-onnx runtime in {lib}")
    binaries = ["--add-binary", f"{audio}:{PORTAUDIO.parent.as_posix()}"]
    for path in dlls + extensions:
        binaries.extend(["--add-binary", f"{path}:{SHERPA.as_posix()}"])
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--clean",
            "--noconfirm",
            "--noupx",
            "--name",
            "Prism",
            "--onedir",
            "--windowed",
            "--icon",
            "assets/prism.ico",
            "--collect-all",
            "sherpa_onnx",
            "--hidden-import",
            "_sounddevice_data",
            *binaries,
            "--add-data",
            "assets/keywords.txt:assets",
            "--add-data",
            "assets/prism.png:assets",
            "--add-data",
            "assets/glyph.png:assets",
            "--add-data",
            "assets/facet-*.png:assets",
            "--add-data",
            "assets/lens.png:assets",
            "run_prism.py",
        ],
        cwd=ROOT,
        check=True,
    )
    subprocess.run(
        [
            sys.executable,
            "-m",
            "PyInstaller",
            "--clean",
            "--noconfirm",
            "--noupx",
            "--onefile",
            "--console",
            "--name",
            "Prism-MCP",
            "--icon",
            "assets/prism.ico",
            "--exclude-module",
            "numpy",
            "--exclude-module",
            "PIL",
            "run_mcp.py",
        ],
        cwd=ROOT,
        check=True,
    )
    copy(ROOT / "dist/Prism-MCP.exe", APP / "Prism-MCP.exe")
    # Some versions of the sounddevice hook collect every bundled ABI.
    for path in RUNTIME.rglob("*portaudio*"):
        if (
            path.is_file()
            and path.suffix.lower() in {".dll", ".dylib"}
            and path != RUNTIME / PORTAUDIO
        ):
            path.unlink()
    for rel in [
        PORTAUDIO,
        Path("assets/keywords.txt"),
        Path("assets/prism.png"),
        Path("assets/glyph.png"),
        Path("assets/lens.png"),
        *(Path(f"assets/facet-{i}.png") for i in range(3)),
        *(SHERPA / p.name for p in dlls + extensions),
    ]:
        if not (RUNTIME / rel).is_file():
            raise FileNotFoundError(RUNTIME / rel)


def archive() -> None:
    OUT.mkdir(exist_ok=True)
    target = OUT / "Prism-Windows-x64.zip"
    with ZipFile(target, "w", ZIP_DEFLATED, compresslevel=6) as bundle:
        for path in sorted(APP.rglob("*")):
            if path.is_symlink() or path.is_junction():
                raise ValueError(f"Unexpected link in distribution: {path}")
            if path.is_file():
                bundle.write(path, path.relative_to(APP.parent).as_posix())
    with target.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    (OUT / "SHA256SUMS").write_text(
        f"{digest}  {target.name}\n", encoding="ascii", newline="\n"
    )


def main() -> None:
    if sysconfig.get_platform() != "win-amd64" or sys.version_info[:2] != (3, 12):
        raise SystemExit("Run with Windows x64 Python 3.12.")
    sys.path.insert(0, str(ROOT))
    from prism.models import PACKS, valid

    files = [(Path(rel), sha) for *_, items in PACKS for rel, (_, sha) in items.items()]
    if len(files) != 8 or len({rel for rel, _ in files}) != 8:
        raise ValueError("Unexpected offline model manifest")
    for rel, sha in files:
        if (
            rel.is_absolute()
            or ".." in rel.parts
            or not valid(ROOT / "models" / rel, sha)
        ):
            raise ValueError(f"Missing or invalid model: {rel}")
    freeze()
    for rel, sha in files:
        path = APP / "models" / rel
        copy(ROOT / "models" / rel, path)
        if not valid(path, sha):
            raise ValueError(f"Packaged model checksum mismatch: {rel}")
    for name in ("LICENSE", "README.md", "THIRD_PARTY.md", "assets/prism.png"):
        copy(ROOT / name, APP / name)
    notices()
    env = os.environ.copy()
    env.pop("SD_ENABLE_ASIO", None)
    subprocess.run(
        [APP / "Prism.exe", "--self-test"], cwd=APP, env=env, timeout=90, check=True
    )
    result = subprocess.run(
        [APP / "Prism-MCP.exe"],
        input=b'{"jsonrpc":"2.0","id":1,"method":"tools/list"}\n',
        cwd=APP,
        env=env,
        timeout=50,
        check=True,
        capture_output=True,
    )
    if len(json.loads(result.stdout)["result"]["tools"]) != 9:
        raise RuntimeError("MCP tools unavailable")
    print("Packaged GUI and MCP smoke tests passed.")
    archive()


if __name__ == "__main__":
    main()
