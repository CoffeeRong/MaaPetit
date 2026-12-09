"""Prepare and verify a pinned Windows x64 runtime; package source and binaries.

Requires Python 3.11+ on the build host. Uses only the standard library.
"""
from __future__ import annotations

import argparse
from fnmatch import fnmatchcase
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import platform
import shutil
import subprocess
import sys
import tarfile
import time
import tempfile
import tomllib
import urllib.request
import uuid
import zipfile
from typing import Literal

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".build" / "downloads"
SOURCE_DIRS = ("agent", "ai", "client", "resource", "tasks", "options", "docs", "build", "scripts", "tests", "licenses", ".github")
SOURCE_FILES = ("interface.json", ".gitignore", ".gitattributes", ".node-version",
                "rust-toolchain.toml", "requirements.txt", "requirements.lock",
                "README.md", "README.en.md", "CHANGELOG.md",
                "THIRD_PARTY_NOTICES.md", "LICENSE", "LICENSE.md")
RUNTIME_DIRS = ("agent", "ai", "resource", "tasks", "options")
GENERATED_DIRS = {"node_modules", "target", "dist", "__pycache__", ".git", "schemas", ".cloudflare", ".wrangler"}
GENERATED_SUFFIXES = {".pyc", ".pyo", ".pdb"}
LOCAL_HELPER_PATTERNS = (
    "AGENTS*.md", "CLAUDE*.md", "GEMINI*.md", "SKILL.md",
    ".agents", ".codex", ".claude", ".gemini", ".cursor", ".windsurf",
    ".opencode", ".continue", ".cline", ".roo", ".kilocode", ".aider*",
    ".cursorrules", ".cursorignore", ".clinerules", ".windsurfrules",
    ".roorules", ".roomodes", ".mcp.json", ".local",
)
LOCAL_GITHUB_HELPERS = {"copilot-instructions.md", "instructions", "prompts", "agents"}


def is_local_helper(path: Path, *, root: Path | None = None) -> bool:
    # Archives may be built from an extracted source tree without Git metadata.
    parts = path.relative_to(root or ROOT).parts
    # ai/ is the published standard for users' own AI tools, not personal material.
    if parts[:1] == ("ai",):
        return False
    return (any(fnmatchcase(part, pattern) for part in parts for pattern in LOCAL_HELPER_PATTERNS)
            or (len(parts) >= 2 and parts[0] == ".github" and parts[1] in LOCAL_GITHUB_HELPERS))


def runtime_ignored(directory: str, names: list[str]) -> list[str]:
    return [name for name in names
            if name == "__pycache__" or name.endswith(".pyc")
            or is_local_helper(Path(directory) / name)]


def read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as error:
        raise ValueError(f"Invalid JSON in {path}: {error}") from error


def sha256(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def source_files():
    if (ROOT / ".git").exists():
        result = subprocess.run(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard",
             "--", *SOURCE_FILES, *SOURCE_DIRS],
            cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        if result.returncode == 0:
            seen = set()
            for entry in sorted(result.stdout.decode("utf-8").split("\0")):
                if not entry:
                    continue
                path = ROOT / entry
                if (path not in seen and path.is_file()
                        and not any(part in GENERATED_DIRS for part in path.relative_to(ROOT).parts)
                        and path.suffix not in GENERATED_SUFFIXES
                        and not path.name.startswith((".env", ".dev.vars"))
                        and not is_local_helper(path)):
                    seen.add(path)
                    yield path
            return
    for name in SOURCE_FILES:
        path = ROOT / name
        if path.is_file() and not is_local_helper(path):
            yield path
    for name in SOURCE_DIRS:
        directory = ROOT / name
        if not directory.is_dir():
            continue
        # Prune generated directories before descending (Cargo targets can be huge).
        for current, dirs, files in os.walk(directory):
            dirs[:] = sorted(d for d in dirs
                             if d not in GENERATED_DIRS and not is_local_helper(Path(current) / d))
            for filename in sorted(files):
                path = Path(current) / filename
                if (path.suffix not in GENERATED_SUFFIXES
                        and not filename.startswith((".env", ".dev.vars"))
                        and not is_local_helper(path)):
                    yield path


def verify_source():
    lock = read_json(ROOT / "build/runtime.lock.json")
    requirements = [line.strip() for line in (ROOT / "requirements.txt").read_text(encoding="utf-8").splitlines()
                    if line.strip() and not line.startswith("#")]
    expected = [f"{wheel['package']}=={wheel['version']}" for wheel in lock["wheels"]]
    if sorted(requirements) != sorted(expected):
        raise ValueError("requirements.txt and runtime.lock.json differ")
    expected_hashes = [f"{wheel['package']}=={wheel['version']} --hash=sha256:{wheel['sha256']}"
                       for wheel in lock["wheels"]]
    locked_lines = [line.strip() for line in (ROOT / "requirements.lock").read_text(encoding="utf-8").splitlines()
                    if line.strip() and not line.startswith("#")]
    if sorted(locked_lines) != sorted(expected_hashes):
        raise ValueError("requirements.lock and runtime.lock.json differ")
    versions = [read_json(ROOT / "client/package.json")["version"],
                read_json(ROOT / "client/src-tauri/tauri.conf.json")["version"],
                tomllib.loads((ROOT / "client/src-tauri/Cargo.toml").read_text(encoding="utf-8"))["package"]["version"]]
    if len(set(versions)) != 1:
        raise ValueError(f"Client versions differ: {versions}")
    for model in read_json(ROOT / "build/resource-models.lock.json")["files"]:
        path = ROOT / model["path"]
        if path.stat().st_size != model["size"] or sha256(path) != model["sha256"]:
            raise ValueError(f"Resource model changed: {model['path']}")
    interface = read_json(ROOT / "interface.json")
    for imported in interface.get("import", []):
        if not (ROOT / imported).is_file():
            raise ValueError(f"Missing interface import: {imported}")
    for lang, lang_path in interface.get("languages", {}).items():
        if not (ROOT / lang_path).is_file():
            raise ValueError(f"Missing interface language file [{lang}]: {lang_path}")
    files = list(source_files())
    for path in files:
        # TypeScript config files use JSONC and are checked by the frontend build.
        if path.suffix == ".json" and not path.name.startswith("tsconfig"):
            read_json(path)
        elif path.suffix == ".py":
            compile(path.read_text(encoding="utf-8-sig"), str(path), "exec")
        if path.stat().st_size >= 100 * 1024 * 1024:
            raise ValueError(f"Source file exceeds GitHub's 100 MiB limit: {path}")
    size = sum(path.stat().st_size for path in files)
    print(f"Source verified: {len(files)} files, {size / 1024**2:.1f} MiB. Resource model hashes verified.", flush=True)
    return files


def download(artifact: dict) -> Path:
    CACHE.mkdir(parents=True, exist_ok=True)
    path = CACHE / artifact["name"]
    if path.is_file() and sha256(path) == artifact["sha256"]:
        return path
    temporary = path.with_name(path.name + ".part")
    for attempt in range(3):
        try:
            print(f"Downloading {artifact['name']}", flush=True)
            request = urllib.request.Request(artifact["url"], headers={"User-Agent": "MaaPetit-build"})
            with urllib.request.urlopen(request, timeout=180) as response, temporary.open("wb") as out:
                shutil.copyfileobj(response, out)
            if sha256(temporary) != artifact["sha256"]:
                raise ValueError(f"SHA-256 mismatch: {artifact['name']}")
            temporary.replace(path)
            return path
        except (OSError, ValueError):
            if attempt == 2:
                raise
            time.sleep(2 * (attempt + 1))
    raise RuntimeError("Unreachable")


def extract_member(archive: zipfile.ZipFile, member: zipfile.ZipInfo, destination: Path, relative: str):
    path = PurePosixPath(relative)
    if path.is_absolute() or ".." in path.parts or "\\" in relative or ":" in relative:
        raise ValueError(f"Unsafe archive path: {relative}")
    target = destination.joinpath(*path.parts).resolve()
    if not target.is_relative_to(destination.resolve()):
        raise ValueError(f"Unsafe archive path: {relative}")
    if member.is_dir():
        target.mkdir(parents=True, exist_ok=True)
        return
    target.parent.mkdir(parents=True, exist_ok=True)
    with archive.open(member) as source, target.open("wb") as out:
        shutil.copyfileobj(source, out)


def build_output(path: Path) -> Path:
    path = path.resolve()
    # Generated files must stay separate from the installed runtime and source.
    if not any(path.is_relative_to(ROOT / area) and path != ROOT / area for area in (".build", "artifacts")):
        raise ValueError("Output must be a subdirectory of .build/ or artifacts/")
    if path.exists() and any(path.iterdir()):
        raise ValueError(f"Output is not empty; choose a new output directory: {path}")
    path.mkdir(parents=True, exist_ok=True)
    return path


def prepare(output: Path, *, verify: bool = True) -> Path:
    if platform.system() != "Windows" or platform.machine().lower() not in ("amd64", "x86_64"):
        raise RuntimeError("This runtime targets Windows x64 only")
    if verify:
        verify_source()
    output = build_output(output)
    lock = read_json(ROOT / "build/runtime.lock.json")
    py_tag = "".join(lock["python_version"].split(".")[:2])
    with zipfile.ZipFile(download(lock["python"])) as archive:
        for member in archive.infolist():
            extract_member(archive, member, output / "python", member.filename)
    (output / f"python/python{py_tag}._pth").write_text(
        f"python{py_tag}.zip\n.\nLib/site-packages\nimport site\n", encoding="utf-8")
    with zipfile.ZipFile(download(lock["maafw"])) as archive:
        for member in archive.infolist():
            if member.filename.startswith("bin/") and member.filename.endswith(".dll"):
                extract_member(archive, member, output / "maafw", member.filename[4:])
            elif member.filename.startswith("share/MaaAgentBinary/") and not member.is_dir():
                extract_member(archive, member, output / "maafw/MaaAgentBinary",
                               member.filename[len("share/MaaAgentBinary/"):])
            elif member.filename == "LICENSE.md":
                extract_member(archive, member, output / "licenses", "MaaFramework-LGPL-3.0.md")
    for wheel in lock["wheels"]:
        with zipfile.ZipFile(download(wheel)) as archive:
            for member in archive.infolist():
                # The SDK supplies identical native DLLs in maafw/. Avoid a duplicate set.
                if member.filename.startswith("maa/bin/"):
                    continue
                parts = PurePosixPath(member.filename).parts
                if not parts:
                    continue
                if parts[0].endswith(".data"):
                    if len(parts) < 3 or parts[1] not in ("purelib", "platlib"):
                        continue  # Console entry points are not used by the embedded runtime.
                    relative = "/".join(parts[2:])
                else:
                    relative = member.filename
                extract_member(archive, member, output / "python/Lib/site-packages", relative)
    for directory in RUNTIME_DIRS:
        shutil.copytree(ROOT / directory, output / directory, ignore=runtime_ignored)
    shutil.copy2(ROOT / "interface.json", output / "interface.json")
    if (ROOT / "licenses").is_dir():
        shutil.copytree(ROOT / "licenses", output / "licenses", dirs_exist_ok=True)
    shutil.copytree(ROOT / "docs", output / "docs", ignore=runtime_ignored, dirs_exist_ok=True)
    for name in ("README.md", "README.en.md", "CHANGELOG.md",
                 "THIRD_PARTY_NOTICES.md", "LICENSE", "LICENSE.md"):
        if (ROOT / name).is_file():
            (output / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, output / name)
    shutil.copy2(ROOT / "build/runtime.lock.json", output / "runtime-manifest.json")
    # This inventory is read only after a client-side DLL load failure.
    # Keeping it beside the DLLs also lets incremental updates replace it.
    framework_files = {
        path.name: {"size": path.stat().st_size, "sha256": sha256(path)}
        for path in sorted((output / "maafw").glob("*.dll"))
    }
    (output / "maafw/integrity.json").write_text(json.dumps({
        "schema_version": 1, "maafw_version": lock["maafw_version"], "files": framework_files,
    }, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    verify_runtime(output)
    print(f"Runtime prepared: {output}", flush=True)
    return output


def verify_runtime(output: Path):
    output = output.resolve()
    lock = read_json(ROOT / "build/runtime.lock.json")
    # Importing main registers actions/recognitions; it does not start the socket server or control the game.
    check = """
import importlib.metadata, json, pathlib, sys
import cv2, numpy, scipy, strenum
from maa.library import Library
from maa.resource import Resource
from maa.tasker import Tasker
root = pathlib.Path.cwd()
expected = json.loads(sys.argv[1])
assert '.'.join(map(str, sys.version_info[:3])) == expected['python_version']
for package in expected['wheels']:
    actual = importlib.metadata.version(package['package']).lstrip('v')
    assert actual == package['version'], (package['package'], actual, package['version'])
assert Library.version().lstrip('v') == expected['maafw_version'], Library.version()
Tasker.set_log_dir(str(root / 'debug'))
resource = Resource()
resource.use_cpu()
job = resource.post_bundle(root / 'resource').wait()
assert job.succeeded and resource.loaded, 'MaaFramework resource loading failed'
print('Runtime verified: pinned dependency versions, OCR and pipeline resource loading.')
"""
    env = os.environ.copy()
    env["MAAFW_BINARY_PATH"] = str(output / "maafw")
    env["PYTHONUTF8"] = "1"
    checks = [(check, [json.dumps(lock)]),
              ("import runpy; runpy.run_path('agent/main.py', run_name='maapetit_import_check'); "
               "print('Agent imports and action/recognition registrations verified.')", [])]
    # Resource/client and agent/server bindings require separate native library contexts.
    for code, arguments in checks:
        result = subprocess.run([str(output / "python/python.exe"), "-B", "-c", code, *arguments],
                                cwd=output, env=env, timeout=180)
        if result.returncode:
            raise RuntimeError(f"Runtime verification failed with exit code {result.returncode}; see output above")


def write_zip(path: Path, files, base: Path):
    temporary = path.with_name(path.name + ".partial")
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED,
                         compresslevel=6, strict_timestamps=False) as archive:
        for source in sorted(files):
            archive.write(source, source.relative_to(base).as_posix())
    temporary.replace(path)


def collect_dependency_licenses(output: Path):
    """Keep notices for installed JS packages and locally compiled registry crates."""
    output = output.resolve()
    index = []

    def collect(directory: Path, category: str, name: str, version: str, declared_license):
        notices = []
        for current, dirs, files in os.walk(directory):
            dirs[:] = [item for item in dirs if item not in {"node_modules", ".git", "target", "tests"}]
            for filename in files:
                upper = filename.upper()
                if not upper.startswith(("LICENSE", "LICENCE", "NOTICE", "COPYRIGHT", "COPYING")):
                    continue
                source = Path(current) / filename
                relative = source.relative_to(directory)
                destination = output / "licenses/dependencies" / category / f"{name.replace('/', '__')}@{version}" / relative
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, destination)
                notices.append(destination.relative_to(output).as_posix())
        index.append({"ecosystem": category, "package": name, "version": version,
                      "declared_license": declared_license, "notices": notices})

    modules = ROOT / "client/node_modules/.pnpm"
    if not modules.is_dir():
        raise FileNotFoundError("Install the locked frontend dependencies before packaging")
    for package_json in sorted(modules.glob("*/node_modules/*/package.json")) + sorted(modules.glob("*/node_modules/@*/*/package.json")):
        if package_json.is_symlink() or package_json.parent.is_symlink():
            continue
        info = read_json(package_json)
        collect(package_json.parent, "npm", info["name"], info["version"], info.get("license"))

    cargo_home = Path(os.environ.get("CARGO_HOME") or
                      (ROOT / ".build/cargo" if (ROOT / ".build/cargo").is_dir() else Path.home() / ".cargo"))
    registry_src = cargo_home / "registry/src"
    registry_cache = cargo_home / "registry/cache"
    if not registry_src.is_dir() and not registry_cache.is_dir():
        raise FileNotFoundError("The Cargo registry cache from the client build is required for license collection")

    def collect_from_crate_archive(crate_path: Path, name: str, version: str):
        prefix = f"{name}-{version}/"
        declared_license = None
        notices = []
        dest_root = (output / "licenses/dependencies/cargo" / f"{name.replace('/', '__')}@{version}").resolve()
        with tarfile.open(crate_path, "r:gz") as archive:
            members = archive.getmembers()
            for member in members:
                if member.isfile() and member.name == f"{prefix}Cargo.toml":
                    extracted = archive.extractfile(member)
                    if extracted is not None:
                        metadata = tomllib.loads(extracted.read().decode("utf-8"))["package"]
                        declared_license = metadata.get("license")
                    break
            for member in members:
                if not member.isfile() or not member.name.startswith(prefix):
                    continue
                relative_str = member.name[len(prefix):]
                rel_path = PurePosixPath(relative_str)
                if not rel_path.parts or rel_path.is_absolute() or ".." in rel_path.parts:
                    continue
                if any(part in {"node_modules", ".git", "target", "tests"} for part in rel_path.parts[:-1]):
                    continue
                if not rel_path.parts[-1].upper().startswith(("LICENSE", "LICENCE", "NOTICE", "COPYRIGHT", "COPYING")):
                    continue
                destination = dest_root.joinpath(*rel_path.parts).resolve()
                if not destination.is_relative_to(dest_root):
                    raise ValueError(f"Unsafe crate archive path: {member.name}")
                destination.parent.mkdir(parents=True, exist_ok=True)
                extracted = archive.extractfile(member)
                if extracted is not None:
                    with extracted, destination.open("wb") as out_stream:
                        shutil.copyfileobj(extracted, out_stream)
                    notices.append(destination.relative_to(output.resolve()).as_posix())
        index.append({"ecosystem": "cargo", "package": name, "version": version,
                      "declared_license": declared_license, "notices": notices})

    packages = tomllib.loads((ROOT / "client/src-tauri/Cargo.lock").read_text(encoding="utf-8"))["package"]
    cargo_collected = 0
    for dependency in packages:
        if not dependency.get("source", "").startswith("registry+"):
            continue
        directories = list(registry_src.glob(f"*/{dependency['name']}-{dependency['version']}")) if registry_src.is_dir() else []
        if directories:
            directory = directories[0]
            metadata = tomllib.loads((directory / "Cargo.toml").read_text(encoding="utf-8"))["package"]
            collect(directory, "cargo", dependency["name"], dependency["version"], metadata.get("license"))
            cargo_collected += 1
            continue
        crates = list(registry_cache.glob(f"*/{dependency['name']}-{dependency['version']}.crate")) if registry_cache.is_dir() else []
        if crates:
            collect_from_crate_archive(crates[0], dependency["name"], dependency["version"])
            cargo_collected += 1
            continue
        # Dependencies for other target platforms were not downloaded or compiled locally.
    if cargo_collected == 0:
        raise FileNotFoundError("No compiled Cargo crate sources or .crate archives found for license collection")
    path = output / "licenses/dependencies/index.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(index, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"Preserved license files for {len(index)} installed JS/Rust dependencies.", flush=True)


CLIENT_CACHE_SCHEMA = 1


def expected_client_version() -> str:
    return read_json(ROOT / "client/package.json")["version"]


def validate_client_cache(cache_dir: Path) -> tuple[Path, Path]:
    cache_dir = cache_dir.resolve()
    meta_path = cache_dir / "meta.json"
    exe_path = cache_dir / "mxu.exe"
    licenses_dir = cache_dir / "licenses/dependencies"
    index_path = licenses_dir / "index.json"
    for required in (meta_path, exe_path, index_path):
        if not required.is_file():
            raise ValueError(f"Client cache missing {required.name}: {required}")
    meta = read_json(meta_path)
    if meta.get("schema_version") != CLIENT_CACHE_SCHEMA:
        raise ValueError(f"Unsupported client cache schema_version: {meta.get('schema_version')}")
    expected_version = expected_client_version()
    if meta.get("client_version") != expected_version:
        raise ValueError(f"Client cache version mismatch: cached {meta.get('client_version')} != {expected_version}")
    if sha256(exe_path) != meta.get("exe_sha256"):
        raise ValueError("Client cache mxu.exe SHA-256 mismatch")
    if sha256(index_path) != meta.get("licenses_index_sha256"):
        raise ValueError("Client cache licenses index SHA-256 mismatch")
    entries = read_json(index_path)
    if not isinstance(entries, list) or not entries:
        raise ValueError("Client cache licenses index is empty or invalid")
    for entry in entries:
        for notice in entry.get("notices", []):
            notice_path = (cache_dir / notice).resolve()
            if not notice_path.is_relative_to(licenses_dir) or not notice_path.is_file():
                raise ValueError(f"Client cache missing license notice: {notice}")
    return exe_path, licenses_dir


def save_client_cache(cache_dir: Path, executable: Path, licenses_dir: Path):
    cache_dir = cache_dir.resolve()
    temp_dir = cache_dir.with_name(f"{cache_dir.name}.tmp-{uuid.uuid4().hex[:8]}")
    try:
        temp_dir.mkdir(parents=True, exist_ok=True)
        cached_exe = temp_dir / "mxu.exe"
        cached_licenses = temp_dir / "licenses/dependencies"
        shutil.copy2(executable, cached_exe)
        shutil.copytree(licenses_dir, cached_licenses)
        meta = {
            "schema_version": CLIENT_CACHE_SCHEMA,
            "client_version": expected_client_version(),
            "exe_sha256": sha256(cached_exe),
            "licenses_index_sha256": sha256(cached_licenses / "index.json"),
        }
        (temp_dir / "meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        if cache_dir.exists():
            shutil.rmtree(cache_dir)
        cache_dir.parent.mkdir(parents=True, exist_ok=True)
        temp_dir.replace(cache_dir)
    except Exception:
        if temp_dir.exists():
            shutil.rmtree(temp_dir, ignore_errors=True)
        raise


def find_makensis() -> Path | None:
    candidates = [os.environ.get("MAAPETIT_MAKENSIS"), shutil.which("makensis.exe"), shutil.which("makensis")]
    if nsisdir := os.environ.get("NSISDIR"):
        candidates.append(str(Path(nsisdir) / "makensis.exe"))
    candidates.extend([r"C:\Program Files (x86)\NSIS\makensis.exe", r"C:\Program Files\NSIS\makensis.exe"])
    candidates.extend(str(p) for p in sorted((ROOT / ".build/nsis").glob("*/makensis.exe")))
    return next((Path(p).resolve() for p in candidates if p and Path(p).is_file()), None)


def installer_files(stage_dir: Path) -> list[Path]:
    return sorted(p for p in stage_dir.rglob("*") if p.is_file() and not p.is_symlink()
                  and p.relative_to(stage_dir).parts[0].lower() not in {"debug", "cache", "config", "logs"}
                  and "__pycache__" not in p.relative_to(stage_dir).parts
                  and p.resolve().is_relative_to(stage_dir.resolve())
                  and p.suffix.lower() not in GENERATED_SUFFIXES and not is_local_helper(p, root=stage_dir))


def nsis_string(value: str) -> str:
    if any(ord(c) < 32 for c in value):
        raise ValueError("Control character in installer path")
    return value.replace("$", "$$").replace('"', '$\\"')


def build_installer(stage_dir: Path, version: str, output_exe: Path, *, makensis_path: Path | None = None) -> Path:
    compiler = makensis_path or find_makensis()
    if compiler is None:
        raise FileNotFoundError("NSIS 3 makensis.exe not found; set MAAPETIT_MAKENSIS or use --installer skip")
    if not re_version(version):
        raise ValueError("Invalid installer version")
    stage_dir = stage_dir.resolve()
    if not (stage_dir / "MaaPetit.exe").is_file():
        raise ValueError("Installer input must contain MaaPetit.exe at its root")
    output_exe = output_exe.resolve()
    output_exe.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="maapetit-installer-") as temp:
        clean = Path(temp) / "runtime"
        files = installer_files(stage_dir)
        install_lines, uninstall_lines, directories = [], [], set()
        previous_parent = None
        for source in files:
            rel = source.relative_to(stage_dir)
            destination = clean / rel
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
            parent = "" if rel.parent == Path(".") else str(rel.parent).replace("/", "\\")
            if parent != previous_parent:
                output_path = "$INSTDIR" + ("\\" + nsis_string(parent) if parent else "")
                install_lines.append(f'SetOutPath "{output_path}"')
                previous_parent = parent
            install_lines.append(f'File "/oname={nsis_string(rel.name)}" "{nsis_string(str(destination))}"')
            uninstall_lines.append(f'Delete "$INSTDIR\\{nsis_string(str(rel).replace(chr(47), chr(92)))}"')
            directories.update(p for p in rel.parents if p != Path("."))
        uninstall_lines.extend(f'RMDir "$INSTDIR\\{nsis_string(str(p).replace(chr(47), chr(92)))}"'
                               for p in sorted(directories, key=lambda p: (-len(p.parts), str(p))))
        install_include, uninstall_include = Path(temp) / "install-files.nsh", Path(temp) / "uninstall-files.nsh"
        install_include.write_text("\n".join(install_lines) + "\n", encoding="utf-8-sig")
        uninstall_include.write_text("\n".join(uninstall_lines) + "\n", encoding="utf-8-sig")
        command = [str(compiler), "/INPUTCHARSET", "UTF8", f"/DAPP_VERSION={version}",
                   f"/DOUTPUT_FILE={output_exe}", f"/DINSTALL_FILES={install_include}",
                   f"/DUNINSTALL_FILES={uninstall_include}",
                   f"/DAPP_ICON={ROOT / 'client/src-tauri/icons/icon.ico'}",
                   f"/DAPP_SIZE_KIB={(sum(p.stat().st_size for p in files) + 1023) // 1024}",
                   str(ROOT / "build/installer/maapetit.nsi")]
        subprocess.run(command, cwd=ROOT, check=True)
    if not output_exe.is_file() or not output_exe.stat().st_size:
        raise ValueError("NSIS did not produce an installer")
    return output_exe


def re_version(version: str) -> bool:
    import re
    return re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.-]+)?", version) is not None


def installer_from_input(input_path: Path, output: Path | None = None) -> Path:
    with tempfile.TemporaryDirectory(prefix="maapetit-installer-input-") as temp:
        if input_path.is_dir():
            stage = input_path.resolve()
        elif zipfile.is_zipfile(input_path):
            stage = Path(temp)
            with zipfile.ZipFile(input_path) as archive:
                for entry in archive.infolist():
                    relative = PurePosixPath(entry.filename.replace("\\", "/"))
                    if relative.is_absolute() or ".." in relative.parts or any(":" in p for p in relative.parts):
                        raise ValueError("Unsafe installer ZIP path")
                    archive.extract(entry, stage)
            if not (stage / "MaaPetit.exe").is_file():
                roots = [p.parent for p in stage.glob("*/MaaPetit.exe")]
                if len(roots) != 1:
                    raise ValueError("ZIP must contain one MaaPetit runtime")
                stage = roots[0]
        else:
            raise ValueError("Installer --input must be a portable ZIP or runtime directory")
        version = read_json(stage / "interface.json")["version"]
        return build_installer(stage, version, output or ROOT / "artifacts" / f"MaaPetit-v{version}-win-x86_64-setup.exe")


def package(executable: Path, *, client_cache: Path | None = None, save_cache: Path | None = None,
            installer_mode: Literal["auto", "required", "skip"] = "auto"):
    if installer_mode not in {"auto", "required", "skip"}:
        raise ValueError("Invalid installer mode")
    compiler = None if installer_mode == "skip" else find_makensis()
    if installer_mode == "required" and compiler is None:
        raise FileNotFoundError("NSIS 3 makensis.exe is required for this package build")
    cached_licenses: Path | None = None
    if client_cache is not None:
        executable, cached_licenses = validate_client_cache(client_cache)
    elif not executable.is_file():
        raise FileNotFoundError(f"Build the desktop client first: {executable}")
    files = verify_source()
    version = read_json(ROOT / "interface.json")["version"]
    stage = prepare(ROOT / ".build/staging" / uuid.uuid4().hex, verify=False)
    shutil.copy2(executable, stage / "MaaPetit.exe")
    if cached_licenses is not None:
        shutil.copytree(cached_licenses, stage / "licenses/dependencies", dirs_exist_ok=True)
        print(f"Reused verified prebuilt desktop client cache: {client_cache}", flush=True)
    else:
        collect_dependency_licenses(stage)
        if save_cache is not None:
            save_client_cache(save_cache, executable, stage / "licenses/dependencies")
            print(f"Saved prebuilt desktop client cache: {save_cache}", flush=True)
    # Runtime checks produce logs; only selected release files enter the archive.
    release_files = [path for path in stage.rglob("*") if path.is_file()
                     and path.relative_to(stage).parts[0] not in ("debug", "cache", "config", "logs")
                     and "__pycache__" not in path.parts and path.suffix not in GENERATED_SUFFIXES]
    out = ROOT / "artifacts"
    binary_zip = out / f"MaaPetit-v{version}-win-x86_64.zip"
    source_zip = out / f"MaaPetit-v{version}-source.zip"
    write_zip(binary_zip, release_files, stage)
    write_zip(source_zip, files, ROOT)
    packages = [binary_zip, source_zip]
    installer_exe = out / f"MaaPetit-v{version}-win-x86_64-setup.exe"
    if compiler is not None:
        packages.append(build_installer(stage, version, installer_exe, makensis_path=compiler))
    else:
        print("Installer skipped (--installer skip or NSIS unavailable); portable and source archives are unchanged.", flush=True)
        # Do not accidentally upload a stale installer from a prior package run.
        installer_exe.unlink(missing_ok=True)
    checksum_path = out / f"MaaPetit-v{version}-SHA256SUMS.txt"
    checksum_path.write_text("".join(f"{sha256(path)}  {path.name}\n" for path in packages), encoding="utf-8")
    print(f"Release package: {binary_zip}\nCorresponding source: {source_zip}\nChecksums: {checksum_path}", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("check", help="Verify source manifests and list the public source scope")
    runtime = sub.add_parser("prepare", help="Download, assemble and verify a clean runtime")
    runtime.add_argument("--output", type=Path, required=True)
    verify = sub.add_parser("verify-runtime", help="Verify an already prepared runtime")
    verify.add_argument("--output", type=Path, required=True)
    check_cache = sub.add_parser("check-client-cache", help="Validate a cached prebuilt desktop client")
    check_cache.add_argument("--dir", type=Path, required=True)
    release = sub.add_parser("package", help="Package a newly built executable with a clean runtime")
    release.add_argument("--executable", type=Path, default=ROOT / "client/src-tauri/target/release/mxu.exe")
    release.add_argument("--installer", choices=("auto", "required", "skip"), default="auto")
    installer = sub.add_parser("installer", help="Build an NSIS installer from a portable ZIP or clean staged runtime")
    installer.add_argument("--input", type=Path, required=True)
    installer.add_argument("--output", type=Path)
    release.add_argument("--client-cache", type=Path, default=None,
                         help="Reuse a verified prebuilt client cache directory (mxu.exe + dependency licenses)")
    release.add_argument("--save-client-cache", type=Path, default=None,
                         help="Save freshly built mxu.exe and dependency licenses to a cache directory")
    args = parser.parse_args()
    if args.command == "check":
        files = verify_source()
        manifest = ROOT / ".build/source-files.txt"
        manifest.parent.mkdir(exist_ok=True)
        manifest.write_text("\n".join(sorted(path.relative_to(ROOT).as_posix() for path in files)) + "\n", encoding="utf-8")
        print(f"Public source inventory: {manifest}")
    elif args.command == "prepare":
        prepare(args.output)
    elif args.command == "verify-runtime":
        verify_runtime(args.output)
    elif args.command == "check-client-cache":
        try:
            exe_path, _ = validate_client_cache(args.dir)
        except (OSError, ValueError) as error:
            print(f"Client cache unavailable: {error}", flush=True)
            sys.exit(1)
        print(f"Client cache verified: {exe_path} ({expected_client_version()})", flush=True)
    elif args.command == "installer":
        print(f"Installer: {installer_from_input(args.input, args.output)}", flush=True)
    else:
        package(
            args.executable.resolve(),
            client_cache=args.client_cache.resolve() if args.client_cache else None,
            save_cache=args.save_client_cache.resolve() if args.save_client_cache else None,
            installer_mode=args.installer,
        )


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"Build preparation failed: {error}", file=sys.stderr)
        sys.exit(1)
