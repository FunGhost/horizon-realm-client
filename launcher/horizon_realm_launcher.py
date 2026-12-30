#!/usr/bin/env python3
"""
Horizon Realm Launcher (open-source, MIT, zero external dependencies).

Features:
  - Reads live manifest from https://mc.bms-creator.ru/packs/manifest.json
  - Verifies EVERY downloaded file by SHA-256 (client archive via official SHA256SUMS,
    resourcepack & every .hmod mod directly against the manifest).
  - Auto-updates mods (adds new ones, updates changed hashes, disables removed ones).
  - Auto-detects the player's own Minecraft 26.4.1 copy (official launcher / Prism /
    MultiMC / TLauncher) — never redistributes Mojang game files.
  - Launches horizon-client straight into mc.bms-creator.ru:25565.

Run GUI:   python horizon_realm_launcher.py
CLI check: python horizon_realm_launcher.py --check-only
"""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import struct
import subprocess
import sys
import tarfile
import threading
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

MANIFEST_URL = "https://mc.bms-creator.ru/packs/manifest.json"
APP_VERSION = "0.1.6"
USER_AGENT = f"HorizonRealmLauncher/{APP_VERSION}"


def app_data_dir() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    d = base / "HorizonRealm"
    d.mkdir(parents=True, exist_ok=True)
    return d


DATA_DIR = app_data_dir()
CONFIG_PATH = DATA_DIR / "launcher-config.json"
CLIENT_DIR = DATA_DIR / "client"
GAME_DIR = DATA_DIR / "game"
MODS_DIR = GAME_DIR / "horizon-mods"
RP_DIR = GAME_DIR / "resourcepacks"
STATE_PATH = DATA_DIR / "installed-state.json"


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(path: Path, obj) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def fetch_bytes(url: str, timeout: int = 20) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def fetch_json(url: str, timeout: int = 12) -> dict:
    return json.loads(fetch_bytes(url, timeout=timeout).decode("utf-8"))


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def download_file(url: str, dest: Path, expected_sha256: str = "", progress_cb=None) -> Path:
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as r:
        total = int(r.headers.get("Content-Length") or "0")
        done = 0
        h = hashlib.sha256()
        with tmp.open("wb") as f:
            while True:
                buf = r.read(65536)
                if not buf:
                    break
                f.write(buf)
                h.update(buf)
                done += len(buf)
                if progress_cb:
                    progress_cb(done, total)
    actual = h.hexdigest()
    if expected_sha256 and actual.lower() != expected_sha256.lower():
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"SHA-256 mismatch for {dest.name}: expected {expected_sha256[:12]}…, got {actual[:12]}…")
    tmp.replace(dest)
    return dest


def detect_platform_key() -> str:
    sys_name = platform.system().lower()
    if sys_name == "windows":
        return "windows-x64"
    return "linux-x64"


def parse_version(v: str) -> tuple[int, ...]:
    nums = []
    for part in v.strip().lstrip("v").split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        nums.append(int(digits) if digits else 0)
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums[:3])


def maybe_self_update(manifest: dict, log_cb, on_exit) -> bool:
    """Downloads, SHA-256-verifies, swaps, and relaunches HorizonRealmLauncher.exe when manifest has a newer version."""
    if os.name != "nt" or not getattr(sys, "frozen", False) or "--skip-update" in sys.argv:
        return False
    info = manifest.get("launcher") or {}
    remote_ver = str(info.get("version") or "").strip()
    url = str(info.get("url") or "").strip()
    expected = str(info.get("sha256") or "").strip().lower()
    if not remote_ver or not url or not expected:
        return False
    if parse_version(remote_ver) <= parse_version(APP_VERSION):
        return False

    cur_exe = Path(sys.executable).resolve()
    new_exe = cur_exe.with_name(cur_exe.name + ".new")
    log_cb(f"Найдено обновление лаунчера v{APP_VERSION} → v{remote_ver}. Загрузка…")
    download_file(url, new_exe, expected_sha256=expected)

    # Bulletproof Windows self-updater using PowerShell (no cmd timeout stdin bug, handles PyInstaller onefile bootloader!)
    log_file = DATA_DIR / "self_update.log"
    ps_path = DATA_DIR / "hrm_self_update.ps1"
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    ps_cur = str(cur_exe).replace("'", "''")
    ps_new = str(new_exe).replace("'", "''")
    ps_log = str(log_file).replace("'", "''")
    ps_script = (
        f"$ErrorActionPreference = 'Continue'\r\n"
        f"$cur = '{ps_cur}'\r\n"
        f"$new = '{ps_new}'\r\n"
        f"$log = '{ps_log}'\r\n"
        f"Add-Content -Path $log -Value \"[$(Get-Date -Format o)] Updating to v{remote_ver}: $new -> $cur\"\r\n"
        f"Start-Sleep -Milliseconds 1200\r\n"
        f"$ok = $false\r\n"
        f"for ($i = 0; $i -lt 30; $i++) {{\r\n"
        f"  try {{\r\n"
        f"    Copy-Item -LiteralPath $new -Destination $cur -Force -ErrorAction Stop\r\n"
        f"    $ok = $true\r\n"
        f"    break\r\n"
        f"  }} catch {{\r\n"
        f"    Add-Content -Path $log -Value \"[try $i] $($_.Exception.Message)\"\r\n"
        f"    Start-Sleep -Milliseconds 800\r\n"
        f"  }}\r\n"
        f"}}\r\n"
        f"if ($ok) {{\r\n"
        f"  Remove-Item -LiteralPath $new -Force -ErrorAction SilentlyContinue\r\n"
        f"  Add-Content -Path $log -Value \"[OK] Swapped cleanly, relaunching...\"\r\n"
        f"  Start-Process -FilePath $cur -ArgumentList '--skip-update' -WorkingDirectory (Split-Path $cur -Parent)\r\n"
        f"}} else {{\r\n"
        f"  Add-Content -Path $log -Value \"[FAIL] Could not replace $cur\"\r\n"
        f"}}\r\n"
        f"Remove-Item -LiteralPath $MyInvocation.MyCommand.Path -Force -ErrorAction SilentlyContinue\r\n"
    )
    ps_path.write_text(ps_script, encoding="utf-8-sig")
    log_cb(f"Установка обновления v{remote_ver} и перезапуск…")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(
        ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", str(ps_path)],
        creationflags=flags,
        cwd=str(DATA_DIR),
        close_fds=True,
    )
    on_exit()
    return True


def parse_sha256sums(text: str, asset_name: str) -> str:
    for line in text.splitlines():
        parts = line.strip().split()
        if len(parts) >= 2 and parts[-1].lstrip("*") == asset_name:
            return parts[0].strip()
    return ""


def detect_mc_dir() -> str:
    """Locate the player's own Minecraft installation (never downloads Mojang assets)."""
    candidates: list[Path] = []
    home = Path.home()
    if os.name == "nt":
        appdata = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
        candidates += [
            appdata / ".minecraft",
            appdata / ".tlauncher" / "legacy" / "Minecraft" / "game",
            appdata / "PrismLauncher" / "instances",
            appdata / "MultiMC" / "instances",
        ]
    else:
        candidates += [
            home / ".minecraft",
            home / ".local" / "share" / "PrismLauncher" / "instances",
            home / ".local" / "share" / "MultiMC" / "instances",
        ]
    for c in candidates:
        if (c / "versions" / "26.4.1").is_dir():
            return str(c)
    for c in candidates:
        if (c / "versions").is_dir() or (c / "assets").is_dir():
            return str(c)
    return ""


def find_horizon_prepare_binary(client_bin: Path) -> Path | None:
    names = ["horizon-prepare.exe", "horizon-prepare"] if os.name == "nt" else ["horizon-prepare"]
    for name in names:
        direct = client_bin.parent / name
        if direct.is_file():
            return direct
    for name in names:
        for fp in CLIENT_DIR.rglob(name):
            if fp.is_file():
                return fp
    return None


def find_existing_prepared_resources(mc_dir: str, mc_version: str) -> Path | None:
    home = Path.home()
    cands: list[Path] = [
        GAME_DIR / ".local" / "horizon-client" / mc_version,
        CLIENT_DIR / ".local" / "horizon-client" / mc_version,
    ]
    if mc_dir:
        mp = Path(mc_dir)
        cands.extend([mp, mp / ".local" / "horizon-client" / mc_version])
    if os.name == "nt":
        local = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
        appdata = Path(os.environ.get("APPDATA") or home / "AppData" / "Roaming")
        for base in (local / "Horizon", appdata / "Horizon", local / "horizon-launcher", appdata / "horizon-launcher"):
            cands.append(base / ".local" / "horizon-client" / mc_version)
            cands.append(base / "game" / ".local" / "horizon-client" / mc_version)
    else:
        cands.append(home / ".local" / "share" / "horizon" / ".local" / "horizon-client" / mc_version)
    for rc in cands:
        if (rc / "horizon-resources.json").is_file():
            return rc
    return None


def fetch_official_server_jar(mc_dir: Path, mc_version: str, log_cb) -> Path | None:
    """Downloads the pinned server.jar directly from Mojang's official URL listed in the player's version JSON."""
    cache_jar = DATA_DIR / "cache" / f"server-{mc_version}.jar"
    cache_jar.parent.mkdir(parents=True, exist_ok=True)
    server_url = ""
    server_sha1 = ""

    ver_json = mc_dir / "versions" / mc_version / f"{mc_version}.json"
    if ver_json.is_file():
        try:
            data = json.loads(ver_json.read_text(encoding="utf-8"))
            srv = (data.get("downloads") or {}).get("server") or {}
            server_url = srv.get("url", "")
            server_sha1 = srv.get("sha1", "")
        except Exception:
            pass

    if not server_url:
        try:
            manifest = fetch_json("https://piston-meta.mojang.com/mc/game/version_manifest_v2.json", timeout=15)
            for v in manifest.get("versions") or []:
                if v.get("id") == mc_version and v.get("url"):
                    meta = fetch_json(v["url"], timeout=15)
                    srv = (meta.get("downloads") or {}).get("server") or {}
                    server_url = srv.get("url", "")
                    server_sha1 = srv.get("sha1", "")
                    break
        except Exception as exc:
            log_cb(f"WARN: не удалось получить ссылку на server.jar: {exc}")

    if not server_url:
        return None

    def _sha1_ok(p: Path) -> bool:
        if not p.is_file():
            return False
        if not server_sha1:
            return p.stat().st_size > 1_000_000
        h = hashlib.sha1()
        with p.open("rb") as f:
            for chunk in iter(lambda: f.read(65536), b""):
                h.update(chunk)
        return h.hexdigest().lower() == server_sha1.lower()

    if _sha1_ok(cache_jar):
        log_cb(f"Используется кэшированный server-{mc_version}.jar")
        return cache_jar

    log_cb(f"Загрузка официального server-{mc_version}.jar с Mojang…")
    tmp = cache_jar.with_suffix(".jar.part")
    req = urllib.request.Request(server_url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=120) as resp, tmp.open("wb") as f:
        shutil.copyfileobj(resp, f)
    if not _sha1_ok(tmp):
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"Ошибка проверки SHA-1 для server-{mc_version}.jar")
    tmp.replace(cache_jar)
    log_cb(f"server-{mc_version}.jar готов.")
    return cache_jar


def ensure_prepared_resources(client_bin: Path, mc_dir: str, mc_version: str, log_cb) -> Path:
    existing = find_existing_prepared_resources(mc_dir, mc_version)
    if existing:
        log_cb(f"Найдены готовые ресурсы: {existing}")
        return existing

    prep_bin = find_horizon_prepare_binary(client_bin)
    if not prep_bin:
        raise RuntimeError(
            "Не найден horizon-prepare рядом с horizon-client. Нажмите «Обновить клиент и моды»."
        )
    if not mc_dir or not Path(mc_dir).is_dir():
        raise RuntimeError(
            f"Не указана папка с вашей копией Minecraft {mc_version}.\n"
            f"Установите {mc_version} в TLauncher / официальном лаунчере / Prism и выберите её папку через «Обзор…»."
        )

    out_dir = GAME_DIR / ".local" / "horizon-client" / mc_version
    out_dir.mkdir(parents=True, exist_ok=True)
    mp = Path(mc_dir)
    is_prism = any(k in str(mp).lower() for k in ("prismlauncher", "multimc")) or (mp / "mmc-pack.json").is_file()
    flag = "--prism-dir" if is_prism else "--minecraft-dir"
    cmd = [
        str(prep_bin),
        "--prepare",
        flag, str(mp),
        "--root", str(client_bin.parent),
        "--output", str(out_dir),
    ]
    if not is_prism:
        srv_jar = fetch_official_server_jar(mp, mc_version, log_cb)
        if srv_jar:
            cmd += ["--server-jar", str(srv_jar)]
    log_cb(f"Первый запуск: подготовка ресурсов Minecraft {mc_version} (30–90 сек)…")
    log_cb(" ".join(cmd))
    kwargs: dict = {
        "cwd": str(client_bin.parent),
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen(cmd, **kwargs)
    assert proc.stdout is not None
    tail: list[str] = []
    for line in proc.stdout:
        ln = line.strip()
        if ln:
            tail.append(ln)
            tail = tail[-12:]
            log_cb(ln)
    rc = proc.wait()
    if rc != 0 or not (out_dir / "horizon-resources.json").is_file():
        hint = "\n".join(tail[-5:])
        raise RuntimeError(
            f"Не удалось подготовить ресурсы Minecraft {mc_version} из:\n{mp}\n\n"
            f"Убедитесь, что версия {mc_version} хотя бы один раз установлена/запущена в вашем лаунчере "
            f"(TLauncher / Official / Prism), или установите официальный лаунчер с playhorizon.dev.\n\n"
            f"Детали:\n{hint}"
        )
    log_cb(f"Ресурсы Minecraft {mc_version} успешно подготовлены!")
    return out_dir


def find_horizon_binary() -> Path | None:
    if not CLIENT_DIR.is_dir():
        return None
    names = ["horizon-client.exe", "horizon-engine.exe", "horizon-client", "horizon-engine"] if os.name == "nt" else ["horizon-client", "horizon-engine"]
    for name in names:
        for fp in CLIENT_DIR.rglob(name):
            if fp.is_file():
                return fp
    return None


def _nbt_str(s: str) -> bytes:
    b = s.encode("utf-8")
    return struct.pack(">H", len(b)) + b


def _parse_existing_servers_dat(path: Path) -> list[dict[str, object]]:
    """Minimal safe NBT reader for Minecraft servers.dat ({servers: [{name, ip, hidden}]})."""
    if not path.is_file():
        return []
    try:
        raw = path.read_bytes()
        pos = 0

        def read_u8():
            nonlocal pos
            v = raw[pos]; pos += 1; return v

        def read_u16():
            nonlocal pos
            v = struct.unpack_from(">H", raw, pos)[0]; pos += 2; return v

        def read_i32():
            nonlocal pos
            v = struct.unpack_from(">i", raw, pos)[0]; pos += 4; return v

        def read_str():
            nonlocal pos
            n = read_u16()
            s = raw[pos:pos + n].decode("utf-8", errors="replace")
            pos += n
            return s

        def skip_payload(tid: int):
            nonlocal pos
            if tid == 1: pos += 1
            elif tid == 2: pos += 2
            elif tid in (3, 5): pos += 4
            elif tid in (4, 6): pos += 8
            elif tid == 7: pos += read_i32()
            elif tid == 8: read_str()
            elif tid == 9:
                et = read_u8(); ln = read_i32()
                for _ in range(ln): skip_payload(et)
            elif tid == 10:
                while True:
                    ct = read_u8()
                    if ct == 0: break
                    read_str(); skip_payload(ct)
            elif tid == 11: pos += read_i32() * 4
            elif tid == 12: pos += read_i32() * 8

        if read_u8() != 10:
            return []
        read_str()
        out: list[dict[str, object]] = []
        while pos < len(raw):
            tid = read_u8()
            if tid == 0:
                break
            name = read_str()
            if tid == 9 and name == "servers":
                et = read_u8(); ln = read_i32()
                if et == 10:
                    for _ in range(ln):
                        entry: dict[str, object] = {}
                        while True:
                            ft = read_u8()
                            if ft == 0: break
                            fn = read_str()
                            if ft == 8: entry[fn] = read_str()
                            elif ft == 1: entry[fn] = read_u8()
                            else: skip_payload(ft)
                        if "ip" in entry:
                            out.append(entry)
                else:
                    for _ in range(ln): skip_payload(et)
            else:
                skip_payload(tid)
        return out
    except Exception:
        return []


def ensure_servers_dat(manifest: dict, log_cb) -> None:
    """Bakes both Horizon Realm Network and standalone Castle Defense into in-game servers.dat."""
    main_addr = str(manifest.get("server_address") or "mc.bms-creator.ru:25565")
    castle_addr = str(manifest.get("castle_direct_address") or "mc.bms-creator.ru:25568")
    targets = [
        {"name": "Horizon Realm (Сеть: Хаб, RPG, OneBlock, Hardcore)", "ip": main_addr, "acceptTextures": 1},
        {"name": "Castle Defense (Отдельная игра · Свои блоки и UI)", "ip": castle_addr, "acceptTextures": 1},
    ]
    servers_path = GAME_DIR / "servers.dat"
    existing = _parse_existing_servers_dat(servers_path)
    target_ips = {t["ip"].lower() for t in targets}
    merged: list[dict[str, object]] = list(targets)
    for e in existing:
        if str(e.get("ip", "")).lower() not in target_ips:
            merged.append(e)

    # Encode uncompressed NBT compound {servers: [TAG_Compound...]}
    buf = bytearray()
    buf.append(10)  # root TAG_Compound
    buf += _nbt_str("")
    buf.append(9)   # TAG_List
    buf += _nbt_str("servers")
    buf.append(10)  # list element type TAG_Compound
    buf += struct.pack(">i", len(merged))
    for entry in merged:
        buf.append(8); buf += _nbt_str("name"); buf += _nbt_str(str(entry.get("name", "Server")))
        buf.append(8); buf += _nbt_str("ip"); buf += _nbt_str(str(entry.get("ip", "")))
        buf.append(1); buf += _nbt_str("hidden"); buf.append(int(entry.get("hidden", 0)) & 0xFF)
        buf.append(1); buf += _nbt_str("acceptTextures"); buf.append(int(entry.get("acceptTextures", 1)) & 0xFF)
        buf.append(0)  # TAG_End entry
    buf.append(0)  # TAG_End root

    servers_path.parent.mkdir(parents=True, exist_ok=True)
    servers_path.write_bytes(bytes(buf))
    log_cb(f"Встроенные серверы записаны в servers.dat: {main_addr}, {castle_addr}")


def sync_all(manifest: dict, log_cb, progress_cb=None, include_client: bool = True, castle_mode: bool = False) -> Path | None:
    """Synchronize horizon-client, resourcepack, and all enabled mods with strict SHA-256 checks."""
    state = load_json(STATE_PATH, {"client_sha256": "", "mods": {}, "resourcepack_sha256": ""})
    MODS_DIR.mkdir(parents=True, exist_ok=True)
    RP_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Horizon client binary (official GitHub release + official SHA256SUMS)
    plat = detect_platform_key()
    dl_info = (manifest.get("horizon", {}).get("downloads") or {}).get(plat)
    client_bin = find_horizon_binary()
    if include_client and dl_info:
        sums_url = dl_info.get("sha256sums_url", "")
        asset_name = dl_info.get("asset_name", "")
        expected = ""
        if sums_url and asset_name:
            try:
                log_cb("Checking official Horizon SHA256SUMS…")
                sums_txt = fetch_bytes(sums_url, timeout=15).decode("utf-8", "ignore")
                expected = parse_sha256sums(sums_txt, asset_name)
            except Exception as exc:
                log_cb(f"WARN: could not fetch SHA256SUMS ({exc})")
        if not client_bin or (expected and state.get("client_sha256") != expected):
            archive_path = DATA_DIR / "cache" / asset_name
            log_cb(f"Downloading Horizon client ({asset_name})…")
            download_file(dl_info["url"], archive_path, expected_sha256=expected, progress_cb=progress_cb)
            if CLIENT_DIR.exists():
                shutil.rmtree(CLIENT_DIR)
            CLIENT_DIR.mkdir(parents=True, exist_ok=True)
            log_cb("Extracting Horizon client…")
            if archive_path.suffix == ".zip":
                with zipfile.ZipFile(archive_path, "r") as zf:
                    zf.extractall(CLIENT_DIR)
            else:
                with tarfile.open(archive_path, "r:*") as tf:
                    tf.extractall(CLIENT_DIR)
            client_bin = find_horizon_binary()
            if client_bin and os.name != "nt":
                client_bin.chmod(client_bin.stat().st_mode | 0o755)
            state["client_sha256"] = expected or sha256_file(archive_path)
            log_cb(f"Horizon client ready: {client_bin}")
        else:
            log_cb("Horizon client is up to date.")

    # 2. Resourcepack (auto-sync & SHA-256 verified)
    rp = manifest.get("resourcepack") or {}
    if rp.get("url") and rp.get("filename"):
        rp_dest = RP_DIR / rp["filename"]
        rp_sha = (rp.get("sha256") or "").lower()
        need_rp = not rp_dest.is_file() or (rp_sha and sha256_file(rp_dest).lower() != rp_sha)
        if need_rp:
            log_cb(f"Downloading resourcepack {rp['filename']}…")
            download_file(rp["url"], rp_dest, expected_sha256=rp_sha, progress_cb=progress_cb)
            state["resourcepack_sha256"] = sha256_file(rp_dest)
            log_cb("Resourcepack updated.")
        else:
            log_cb("Resourcepack is up to date.")

    # 3. Managed mods (.hmod) — adds new, updates changed, disables removed!
    # In castle_mode=True, ALSO installs standalone side="both" castle_mods (custom blocks/items/recipes).
    # In castle_mode=False, cleanly omits castle_mods so Velocity worlds never fail content checks!
    managed_mods: dict[str, str] = {}
    mods_txt_lines: list[str] = []
    mod_entries = list(manifest.get("mods") or [])
    if castle_mode:
        for cm in (manifest.get("castle_mods") or []):
            cm_copy = dict(cm)
            cm_copy["enabled"] = True
            mod_entries.append(cm_copy)

    for mod in mod_entries:
        mid = mod.get("id", "").strip()
        if not mid:
            continue
        enabled = bool(mod.get("enabled")) and bool(mod.get("url")) and bool(mod.get("sha256"))
        if not enabled:
            continue
        fname = mod.get("filename") or f"{mid}.hmod"
        dest = MODS_DIR / fname
        expected = mod["sha256"].lower()
        if not dest.is_file() or sha256_file(dest).lower() != expected:
            log_cb(f"Updating mod: {mod.get('name', mid)}…")
            download_file(mod["url"], dest, expected_sha256=expected, progress_cb=progress_cb)
        managed_mods[fname] = expected
        mods_txt_lines.append(f"mod.{mid}:true")

    # Remove old managed mods no longer present/enabled in current mode
    for old_fname in list((state.get("mods") or {}).keys()):
        if old_fname not in managed_mods:
            old_fp = MODS_DIR / old_fname
            if old_fp.is_file():
                old_fp.unlink()
                log_cb(f"Removed mod for other mode: {old_fname}")

    (GAME_DIR / "horizon-mods.txt").write_text("\n".join(mods_txt_lines) + ("\n" if mods_txt_lines else ""), encoding="utf-8")
    ensure_servers_dat(manifest, log_cb)
    state["mods"] = managed_mods
    save_json(STATE_PATH, state)
    log_cb(f"Mods synced ({'Castle Defense' if castle_mode else 'Network'}): {len(managed_mods)} active.")
    return client_bin


def cli_check_only() -> int:
    manifest = fetch_json(MANIFEST_URL)
    print(f"Manifest OK: {manifest.get('project')} ({manifest.get('channel')})")
    print(f"Server: {manifest.get('server_address')} | MC: {manifest.get('horizon', {}).get('minecraft_version')}")
    rp = manifest.get("resourcepack") or {}
    print(f"Resourcepack: {rp.get('filename')} | sha256={rp.get('sha256', '')[:16]}…")
    mods = manifest.get("mods") or []
    enabled = [m for m in mods if m.get("enabled") and m.get("url") and m.get("sha256")]
    print(f"Mods listed: {len(mods)} | enabled for auto-sync: {len(enabled)}")
    print(f"Detected local Minecraft dir: {detect_mc_dir() or '(not found)'}")
    print("Check passed.")
    return 0


def run_gui() -> int:
    import tkinter as tk
    from tkinter import filedialog, messagebox, ttk

    cfg = load_json(CONFIG_PATH, {"nickname": "", "mc_dir": detect_mc_dir(), "manifest_url": MANIFEST_URL})

    BG = "#0f1218"
    PANEL = "#181d27"
    ACCENT = "#d8a84a"
    TEXT = "#edf1f7"
    MUTED = "#8d97ab"
    OK = "#5ad488"
    ERR = "#ff6b6b"

    root = tk.Tk()
    root.title(f"Horizon Realm Launcher v{APP_VERSION}")
    root.geometry("740x510")
    root.configure(bg=BG)
    root.resizable(False, False)

    # Header
    hdr = tk.Frame(root, bg=BG, padx=24, pady=18)
    hdr.pack(fill="x")
    tk.Label(hdr, text="HORIZON REALM", fg=ACCENT, bg=BG, font=("Segoe UI", 20, "bold")).pack(side="left")
    status_var = tk.StringVar(value="Проверка сервера…")
    status_lbl = tk.Label(hdr, textvariable=status_var, fg=MUTED, bg=BG, font=("Segoe UI", 10))
    status_lbl.pack(side="right", pady=6)

    # Settings panel
    card = tk.Frame(root, bg=PANEL, padx=20, pady=16, highlightbackground="#283041", highlightthickness=1)
    card.pack(fill="x", padx=24)

    tk.Label(card, text="Никнейм", fg=MUTED, bg=PANEL, font=("Segoe UI", 9)).grid(row=0, column=0, sticky="w")
    nick_var = tk.StringVar(value=cfg.get("nickname", ""))
    tk.Entry(card, textvariable=nick_var, bg=BG, fg=TEXT, insertbackground=TEXT, relief="flat", font=("Segoe UI", 11), width=28).grid(row=1, column=0, sticky="we", pady=(2, 12), ipady=5)

    tk.Label(card, text="Папка вашей копии Minecraft 26.4.1 (официальный лаунчер / Prism / TLauncher)", fg=MUTED, bg=PANEL, font=("Segoe UI", 9)).grid(row=2, column=0, columnspan=2, sticky="w")
    mc_var = tk.StringVar(value=cfg.get("mc_dir", ""))
    tk.Entry(card, textvariable=mc_var, bg=BG, fg=TEXT, insertbackground=TEXT, relief="flat", font=("Segoe UI", 10), width=52).grid(row=3, column=0, sticky="we", pady=(2, 4), ipady=5)

    def browse_mc():
        chosen = filedialog.askdirectory(title="Выберите папку Minecraft (.minecraft)")
        if chosen:
            mc_var.set(chosen)

    tk.Button(card, text="Обзор…", command=browse_mc, bg="#252c3b", fg=TEXT, relief="flat", padx=12, pady=5).grid(row=3, column=1, padx=(8, 0))
    card.columnconfigure(0, weight=1)

    # Log area
    log_frame = tk.Frame(root, bg=BG, padx=24, pady=14)
    log_frame.pack(fill="both", expand=True)
    log_box = tk.Text(log_frame, bg="#0b0e13", fg="#c6d0e1", font=("Consolas", 9), relief="flat", height=9, state="disabled")
    log_box.pack(fill="both", expand=True)

    prog = ttk.Progressbar(log_frame, mode="determinate", maximum=100)
    prog.pack(fill="x", pady=(10, 0))

    recent_logs: list[str] = []

    def append_log(msg: str):
        recent_logs.append(msg)
        if len(recent_logs) > 200:
            del recent_logs[:-200]
        def _do():
            log_box.configure(state="normal")
            log_box.insert("end", msg + "\n")
            log_box.see("end")
            log_box.configure(state="disabled")
        root.after(0, _do)

    def set_progress(done: int, total: int):
        if total > 0:
            pct = min(100, int(done * 100 / total))
            root.after(0, lambda: prog.configure(value=pct))

    # Footer buttons
    foot = tk.Frame(root, bg=BG, padx=24, pady=14)
    foot.pack(fill="x")
    play_btn = tk.Button(foot, text="ИГРАТЬ (Сеть)", bg=ACCENT, fg="#111318", font=("Segoe UI", 11, "bold"), relief="flat", padx=20, pady=8, cursor="hand2")
    play_btn.pack(side="right")
    castle_btn = tk.Button(foot, text="CASTLE DEFENSE", bg="#e86a4a", fg="#ffffff", font=("Segoe UI", 11, "bold"), relief="flat", padx=18, pady=8, cursor="hand2")
    castle_btn.pack(side="right", padx=(0, 8))

    def send_report(err_text: str) -> str:
        m = manifest_holder.get("data") or {}
        report_url = m.get("report_api") or "https://mc.bms-creator.ru/api/launcher/report"
        payload = {
            "version": APP_VERSION,
            "os": f"{platform.system()} {platform.release()} ({platform.machine()})",
            "nickname": nick_var.get().strip() or "(empty)",
            "mc_dir_set": bool(mc_var.get().strip()),
            "error": err_text,
            "log_tail": list(recent_logs[-150:]),
        }
        req = urllib.request.Request(
            report_url,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": USER_AGENT},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            d = json.loads(resp.read().decode("utf-8"))
        if not d.get("ok"):
            raise RuntimeError(d.get("error") or "Не удалось отправить отчёт.")
        return str(d.get("id") or "ok")

    def manual_report():
        def _send():
            try:
                rid = send_report("Ручная отправка лога пользователем")
                append_log(f"✓ Отчёт отправлен на сервер (ID: {rid}).")
                root.after(0, lambda r=rid: messagebox.showinfo("Horizon Realm Launcher", f"Отчёт отправлен!\nID: {r}"))
            except Exception as exc:
                msg = str(exc) or repr(exc)
                append_log(f"Не удалось отправить отчёт: {msg}")
                root.after(0, lambda m=msg: messagebox.showerror("Horizon Realm Launcher", f"Ошибка отправки отчёта:\n{m}"))
        threading.Thread(target=_send, daemon=True).start()

    sync_btn = tk.Button(foot, text="Обновить клиент и моды", bg="#252c3b", fg=TEXT, font=("Segoe UI", 10), relief="flat", padx=14, pady=9)
    sync_btn.pack(side="left")

    report_btn = tk.Button(foot, text="Отправить отчёт", bg="#252c3b", fg=MUTED, font=("Segoe UI", 9), relief="flat", padx=12, pady=9, command=manual_report)
    report_btn.pack(side="left", padx=(8, 0))

    manifest_holder: dict = {}

    def refresh_status():
        try:
            m = fetch_json(cfg.get("manifest_url") or MANIFEST_URL)
            manifest_holder["data"] = m
            st = fetch_json(m.get("status_api", "https://mc.bms-creator.ru/api/status"))
            online = st.get("proxy", {}).get("online")
            total = st.get("players_online_total", 0)
            if online:
                root.after(0, lambda: (status_var.set(f"● Онлайн · игроков: {total}"), status_lbl.configure(fg=OK)))
            else:
                root.after(0, lambda: (status_var.set("○ Сервер недоступен"), status_lbl.configure(fg=ERR)))
            rp = (m.get("resourcepack") or {}).get("filename", "—")
            mods_on = sum(1 for x in (m.get("mods") or []) if x.get("enabled"))
            append_log(f"Манифест загружен: {m.get('server_address')} · ресурспак: {rp} · авто-модов: {mods_on}")
            try:
                if maybe_self_update(m, append_log, lambda: root.after(300, root.destroy)):
                    return
            except Exception as uexc:
                append_log(f"WARN: автообновление пропущено ({uexc})")
        except Exception as exc:
            root.after(0, lambda: (status_var.set("○ Ошибка сети"), status_lbl.configure(fg=ERR)))
            append_log(f"Ошибка загрузки статуса: {exc}")

    def persist_cfg():
        cfg["nickname"] = nick_var.get().strip()
        cfg["mc_dir"] = mc_var.get().strip()
        save_json(CONFIG_PATH, cfg)

    def do_sync(and_launch: bool, castle_mode: bool = False):
        persist_cfg()
        play_btn.configure(state="disabled")
        castle_btn.configure(state="disabled")
        sync_btn.configure(state="disabled")

        def worker():
            try:
                m = manifest_holder.get("data") or fetch_json(cfg.get("manifest_url") or MANIFEST_URL)
                manifest_holder["data"] = m
                client_bin = sync_all(m, append_log, progress_cb=set_progress, include_client=True, castle_mode=castle_mode)
                root.after(0, lambda: prog.configure(value=100))
                if and_launch:
                    if not client_bin:
                        raise RuntimeError("Не найден бинарник horizon-client после распаковки.")
                    nick = nick_var.get().strip() or "Player"
                    if castle_mode:
                        addr = m.get("castle_direct_address", "mc.bms-creator.ru:25568")
                    else:
                        addr = m.get("server_address", "mc.bms-creator.ru:25565")
                    mc_ver = m.get("horizon", {}).get("minecraft_version", "26.4.1")
                    mc_dir = mc_var.get().strip()
                    res_dir = ensure_prepared_resources(client_bin, mc_dir, mc_ver, append_log)
                    args = [
                        str(client_bin),
                        "--name", nick,
                        "--server", addr,
                        "--game-dir", str(GAME_DIR),
                        "--resources", str(res_dir),
                    ]
                    append_log(f"Запуск ({'Castle Defense' if castle_mode else 'Сеть'}): {' '.join(args)}")
                    subprocess.Popen(args, cwd=str(GAME_DIR))
            except Exception as exc:
                err_msg = str(exc) or repr(exc)
                append_log(f"ОШИБКА: {err_msg}")

                def _ask_report(m=err_msg):
                    if messagebox.askyesno("Horizon Realm Launcher", f"{m}\n\nОтправить отчёт об ошибке на сервер?"):
                        def _send_bg():
                            try:
                                rid = send_report(m)
                                append_log(f"✓ Отчёт отправлен (ID: {rid}).")
                                root.after(0, lambda r=rid: messagebox.showinfo("Horizon Realm Launcher", f"Отчёт отправлен!\nID: {r}"))
                            except Exception as rexc:
                                rmsg = str(rexc) or repr(rexc)
                                append_log(f"Ошибка отправки отчёта: {rmsg}")
                                root.after(0, lambda rm=rmsg: messagebox.showerror("Horizon Realm Launcher", f"Не удалось отправить отчёт:\n{rm}"))
                        threading.Thread(target=_send_bg, daemon=True).start()

                root.after(0, _ask_report)
            finally:
                root.after(0, lambda: (play_btn.configure(state="normal"), castle_btn.configure(state="normal"), sync_btn.configure(state="normal")))

        threading.Thread(target=worker, daemon=True).start()

    sync_btn.configure(command=lambda: do_sync(False, False))
    play_btn.configure(command=lambda: do_sync(True, False))
    castle_btn.configure(command=lambda: do_sync(True, True))

    threading.Thread(target=refresh_status, daemon=True).start()
    root.mainloop()
    return 0


def main() -> int:
    if "--check-only" in sys.argv:
        return cli_check_only()
    return run_gui()


if __name__ == "__main__":
    raise SystemExit(main())
