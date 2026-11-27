"""由 sdist 手工砌 wheel —— 繞過 pip 26.x 解 sdist 嘅 `EEXIST` bug。

⚠️ 陷阱 24：pip 26.x 解 `proxy_tools`（pywebview 嘅依賴，只有 sdist）會報
   `OSError: EEXIST: file already exists, mkdir '.../pip-install-xxx/proxy-tools_xxx'`，
   連 `pip download` 都會死。

正常情況唔需要跑呢個腳本 —— `install.sh` 已經有 fallback
（`pip install proxy_tools || true` 之後再 `pip install -e .`）。
呢個係最後手段：連 `pip install proxy_tools` 都失敗時用。

用法：
    python scripts/fix_proxy_tools_wheel.py
    # 然後 pip install .tmp/wheels/proxy_tools-0.1.0-py3-none-any.whl
"""
from __future__ import annotations

import base64
import csv
import hashlib
import io
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

NAME, VERSION = "proxy_tools", "0.1.0"
DIST = f"{NAME}-{VERSION}"
SDIST_URL = (
    f"https://files.pythonhosted.org/packages/source/{NAME[0]}/{NAME}/"
    f"{NAME}-{VERSION}.tar.gz")
ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / ".tmp" / "wheels"
WHEEL_NAME = f"{NAME}-{VERSION}-py3-none-any.whl"


def download_sdist(dest: Path) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not dest.exists():
        print(f"▶ 下載 {SDIST_URL}")
        with urllib.request.urlopen(SDIST_URL, timeout=60) as resp:
            dest.write_bytes(resp.read())
    return dest


def build_wheel(sdist: Path, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(sdist) as tf:
        inner = f"{DIST}/"
        files: dict[str, bytes] = {}
        for m in tf.getmembers():
            if not m.isfile():
                continue
            rel = m.name[len(inner):] if m.name.startswith(inner) else m.name
            if rel.startswith(f"{NAME}/") or rel in ("PKG-INFO", "setup.py",
                                                     "setup.cfg", "README.rst"):
                files[rel] = tf.extractfile(m).read()

    pkginfo = files.get("PKG-INFO", b"").decode("utf-8", "replace")

    def field(key: str) -> str:
        for line in pkginfo.splitlines():
            if line.startswith(key + ":"):
                return line.split(":", 1)[1].strip()
        return ""

    members: dict[str, bytes] = {
        rel: data for rel, data in files.items() if rel.startswith(f"{NAME}/")
    }
    members[f"{DIST}.dist-info/METADATA"] = (
        "Metadata-Version: 2.1\n"
        f"Name: {NAME}\n"
        f"Version: {VERSION}\n"
        f"Summary: {field('Summary') or 'Proxy toolkit'}\n"
        "License: MIT\n\n").encode()
    members[f"{DIST}.dist-info/WHEEL"] = (
        "Wheel-Version: 1.0\n"
        "Generator: bookrag-fix-proxy-tools\n"
        "Root-Is-Purelib: true\n"
        "Tag: py3-none-any\n").encode()
    members[f"{DIST}.dist-info/top_level.txt"] = f"{NAME}\n".encode()

    record = io.StringIO()
    writer = csv.writer(record, lineterminator="\n")
    for rel in sorted(members):
        data = members[rel]
        digest = base64.urlsafe_b64encode(
            hashlib.sha256(data).digest()).rstrip(b"=").decode()
        writer.writerow([rel, f"sha256={digest}", str(len(data))])
    writer.writerow([f"{DIST}.dist-info/RECORD", "", ""])
    members[f"{DIST}.dist-info/RECORD"] = record.getvalue().encode()

    wheel_path = out_dir / WHEEL_NAME
    with zipfile.ZipFile(wheel_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for rel, data in members.items():
            zf.writestr(rel, data)
    return wheel_path


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="bookrag-sdist-") as tmp:
        sdist = download_sdist(Path(tmp) / f"{DIST}.tar.gz")
        wheel = build_wheel(sdist, OUT_DIR)
    print(f"✅ 砌好：{wheel}")
    print(f"   安裝： pip install {wheel}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
