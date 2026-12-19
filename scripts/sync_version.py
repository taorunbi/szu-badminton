#!/usr/bin/env python3
"""统一管理深羽有约双端版本号（Android build.gradle.kts + Windows version info）。

用法：
  python scripts/sync_version.py --check
  python scripts/sync_version.py --set 1.22.0 --code 12200
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ANDROID_GRADLE = ROOT / "android" / "app" / "build.gradle.kts"
WINDOWS_VERSION = ROOT / "branding" / "windows_version_info.txt"
PYTHON_UI_MAIN = ROOT / "szu_badminton" / "ui" / "main.py"


def parse_semver(version: str) -> tuple[int, int, int]:
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", version.strip())
    if not match:
        raise ValueError(f"版本号必须为 MAJOR.MINOR.PATCH 格式：{version!r}")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def default_version_code(version: str) -> int:
    major, minor, patch = parse_semver(version)
    return major * 10000 + minor * 100 + patch


def read_versions() -> dict[str, object]:
    gradle = ANDROID_GRADLE.read_text(encoding="utf-8")
    win = WINDOWS_VERSION.read_text(encoding="utf-8")
    py_ui = PYTHON_UI_MAIN.read_text(encoding="utf-8")

    code_match = re.search(r"versionCode\s*=\s*(\d+)", gradle)
    name_match = re.search(r'versionName\s*=\s*"([^"]+)"', gradle)
    fv_tuple = re.search(r"filevers=\((\d+),(\d+),(\d+),(\d+)\)", win)
    pv_tuple = re.search(r"prodvers=\((\d+),(\d+),(\d+),(\d+)\)", win)
    fv_str = re.search(r"StringStruct\('FileVersion','([^']+)'\)", win)
    pv_str = re.search(r"StringStruct\('ProductVersion','([^']+)'\)", win)
    py_ver = re.search(r'APP_VERSION\s*=\s*"v([^"]+)"', py_ui)

    if not all([code_match, name_match, fv_tuple, pv_tuple, fv_str, pv_str, py_ver]):
        raise RuntimeError("未能解析 Android、Windows 或 Python UI 版本元数据文件")

    return {
        "android_code": int(code_match.group(1)),
        "android_name": name_match.group(1),
        "win_filevers": tuple(int(x) for x in fv_tuple.groups()),
        "win_prodvers": tuple(int(x) for x in pv_tuple.groups()),
        "win_file_str": fv_str.group(1),
        "win_prod_str": pv_str.group(1),
        "python_ui_ver": py_ver.group(1),
    }


def check_versions() -> int:
    info = read_versions()
    major, minor, patch = parse_semver(str(info["android_name"]))
    expected_tuple = (major, minor, patch, 0)
    expected_code = default_version_code(str(info["android_name"]))
    errors = []
    if info["win_filevers"] != expected_tuple:
        errors.append(f"Windows filevers={info['win_filevers']} 与 Android {info['android_name']} 不一致")
    if info["win_prodvers"] != expected_tuple:
        errors.append(f"Windows prodvers={info['win_prodvers']} 与 Android {info['android_name']} 不一致")
    if info["win_file_str"] != info["android_name"]:
        errors.append(f"Windows FileVersion={info['win_file_str']} 与 Android {info['android_name']} 不一致")
    if info["win_prod_str"] != info["android_name"]:
        errors.append(f"Windows ProductVersion={info['win_prod_str']} 与 Android {info['android_name']} 不一致")
    if info["python_ui_ver"] != info["android_name"]:
        errors.append(f"Python UI APP_VERSION=v{info['python_ui_ver']} 与 Android {info['android_name']} 不一致")
    if info["android_code"] < expected_code:
        errors.append(f"Android versionCode={info['android_code']} 小于按语义版本计算的基准值 {expected_code}")
    if errors:
        for err in errors:
            print(f"[ERROR] {err}", file=sys.stderr)
        return 1
    print(f"[OK] 双端版本一致：{info['android_name']} (Android versionCode={info['android_code']})")
    return 0


def set_versions(version: str, code: int | None) -> int:
    major, minor, patch = parse_semver(version)
    version_code = code if code is not None else default_version_code(version)

    gradle = ANDROID_GRADLE.read_text(encoding="utf-8")
    gradle_new = re.sub(r"versionCode\s*=\s*\d+", f"versionCode = {version_code}", gradle, count=1)
    gradle_new = re.sub(r'versionName\s*=\s*"[^"]+"', f'versionName = "{version}"', gradle_new, count=1)
    ANDROID_GRADLE.write_text(gradle_new, encoding="utf-8")

    tuple_str = f"({major},{minor},{patch},0)"
    win = WINDOWS_VERSION.read_text(encoding="utf-8")
    win_new = re.sub(r"filevers=\(\d+,\d+,\d+,\d+\)", f"filevers={tuple_str}", win, count=1)
    win_new = re.sub(r"prodvers=\(\d+,\d+,\d+,\d+\)", f"prodvers={tuple_str}", win_new, count=1)
    win_new = re.sub(
        r"StringStruct\('FileVersion','[^']+'\)",
        f"StringStruct('FileVersion','{version}')",
        win_new,
        count=1,
    )
    win_new = re.sub(
        r"StringStruct\('ProductVersion','[^']+'\)",
        f"StringStruct('ProductVersion','{version}')",
        win_new,
        count=1,
    )
    WINDOWS_VERSION.write_text(win_new, encoding="utf-8")
    py_ui = PYTHON_UI_MAIN.read_text(encoding="utf-8")
    py_ui_new = re.sub(r'APP_VERSION\s*=\s*"v[^"]+"', f'APP_VERSION = "v{version}"', py_ui, count=1)
    PYTHON_UI_MAIN.write_text(py_ui_new, encoding="utf-8")
    print(f"[OK] 已更新双端版本号至 {version} (Android versionCode={version_code})")
    return check_versions()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="检查或同步深羽有约双端版本号")
    parser.add_argument("--check", action="store_true", help="检查 Android 与 Windows 版本元数据是否一致")
    parser.add_argument("--set", dest="version", help="设置统一版本号，例如 1.22.0")
    parser.add_argument("--code", type=int, default=None, help="可选自定义 Android versionCode")
    args = parser.parse_args(argv)
    if args.version:
        return set_versions(args.version, args.code)
    return check_versions()


if __name__ == "__main__":
    raise SystemExit(main())
