"""Install a private, user-scoped Mihomo instance on a fresh Linux host."""

import gzip
import hashlib
import http.client
import json
import os
from pathlib import Path
import platform
import secrets
import shutil
import socket
import subprocess
import tempfile
import time
import urllib.request


VERSION = "v1.19.36"
# Official release assets and SHA-256 digests from MetaCubeX/mihomo.
PACKAGES = {
    "x86_64": ("amd64-compatible", "fd5dffb1d8b3a9428fc63b42dc31c7620165cb46a76e0fe313eb1d41ef4d0f69"),
    "aarch64": ("arm64", "8ded8c0519e8c10cecdc0e41f1317e798c47947f7337c91a562600ab3ce60925"),
}
HOME_DIR = Path.home()
DATA = HOME_DIR / ".local/share/mihomo-proxy"
CONFIG = HOME_DIR / ".config/mihomo-proxy/config"
UNIT = HOME_DIR / ".config/systemd/user/mihomo-proxy.service"
CORE = DATA / "mihomo"
YAML = DATA / "config.yaml"
SERVICE = """[Unit]
Description=Mihomo for mihomo-proxy

[Service]
ExecStart="%h/.local/share/mihomo-proxy/mihomo" -d "%h/.local/share/mihomo-proxy" -f "%h/.local/share/mihomo-proxy/config.yaml"
Restart=on-failure
RestartSec=5
UMask=0077

[Install]
WantedBy=default.target
"""


def systemctl(*args):
    subprocess.run(["systemctl", "--user", *args], check=True)


def ensure_boot_start():
    uid = str(os.getuid())
    enabled = subprocess.run(
        ["systemctl", "--user", "is-enabled", UNIT.name], stdout=subprocess.PIPE, text=True
    )
    if enabled.returncode or enabled.stdout.strip() != "enabled":
        raise RuntimeError("用户服务未持久启用，请检查 systemctl --user is-enabled mihomo-proxy。")

    query = ["loginctl", "show-user", uid, "--property=Linger", "--value"]
    if subprocess.check_output(query, text=True).strip() != "yes":
        command = ["loginctl", "enable-linger", uid]
        result = subprocess.run(["loginctl", "--no-ask-password", "enable-linger", uid])
        if result.returncode and shutil.which("sudo"):
            print("启用当前用户的无人登录自启动需要管理员授权。", flush=True)
            subprocess.run(["sudo", *command])
        if subprocess.check_output(query, text=True).strip() != "yes":
            raise RuntimeError(
                f"无人登录自启动未生效。请管理员执行 loginctl enable-linger {uid}，"
                "然后重新运行 ./install.sh --with-mihomo。"
            )
    print("已确认无人登录开机自启动（Linger=yes）。")


def download_core(folder):
    arch = platform.machine()
    if arch not in PACKAGES:
        raise RuntimeError(f"暂不支持架构 {arch}，需要 x86_64 或 aarch64。")
    name, digest = PACKAGES[arch]
    url = (f"https://github.com/MetaCubeX/mihomo/releases/download/{VERSION}/"
           f"mihomo-linux-{name}-{VERSION}.gz")
    print(f"下载 Mihomo {VERSION} ({name})…", flush=True)
    archive = folder / "mihomo.gz"
    checksum = hashlib.sha256()
    with urllib.request.urlopen(url, timeout=60) as response, archive.open("wb") as output:
        for chunk in iter(lambda: response.read(1024 * 1024), b""):
            checksum.update(chunk)
            output.write(chunk)
    if checksum.hexdigest() != digest:
        raise RuntimeError(f"下载包 SHA-256 校验失败（收到 {archive.stat().st_size} 字节），请检查网络后重试。")
    with gzip.open(archive, "rb") as source, (folder / "mihomo").open("wb") as output:
        shutil.copyfileobj(source, output)
    (folder / "mihomo").chmod(0o700)
    archive.unlink()


def prepare():
    for port in (7890, 9090):
        with socket.socket() as probe:
            try:
                probe.bind(("127.0.0.1", port))
            except OSError as exc:
                raise RuntimeError(f"本机端口 {port} 不可用，请检查已有代理。") from exc
    secret = secrets.token_hex(32)
    DATA.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DATA.parent) as tmp:
        folder = Path(tmp)
        download_core(folder)
        (folder / "config.yaml").write_text(
            "mixed-port: 7890\nallow-lan: false\nmode: rule\n"
            "external-controller: 127.0.0.1:9090\n"
            f'secret: "{secret}"\n'
            "profile:\n  store-selected: true\n", encoding="utf-8")
        subprocess.run([str(folder / "mihomo"), "-t", "-d", tmp,
                        "-f", str(folder / "config.yaml")], check=True)
        template = (Path(__file__).resolve().parents[1] / "config.example").read_text(encoding="utf-8")
        settings = template.replace("API_SECRET=\n", f"API_SECRET={secret}\n")
        settings = settings.replace("MIHOMO_CONFIG=/etc/mihomo/config.yaml", f"MIHOMO_CONFIG={YAML}")
        settings = settings.replace("MIHOMO_BIN=mihomo", f"MIHOMO_BIN={CORE}")
        (folder / "cli.config").write_text(settings, encoding="utf-8")
        (folder / UNIT.name).write_text(SERVICE, encoding="utf-8")
        folder.rename(DATA)


def activate():
    # Move staged files only once. A retry after interruption reuses the same secret.
    for target in (CONFIG, UNIT):
        staged = DATA / ("cli.config" if target == CONFIG else UNIT.name)
        if staged.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists():
                os.link(staged, target)
            if not target.samefile(staged):
                raise RuntimeError(f"已有配置冲突：{target}")
            staged.unlink()
    systemctl("daemon-reload")
    systemctl("enable", "--now", UNIT.name)
    secret = next(line.split("=", 1)[1] for line in CONFIG.read_text().splitlines()
                  if line.startswith("API_SECRET="))
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request("http://127.0.0.1:9090/configs",
                                 headers={"Authorization": "Bearer " + secret})
    for _ in range(30):
        try:
            with opener.open(req, timeout=1) as response:
                if json.load(response).get("mixed-port") == 7890:
                    return
        except OSError:
            pass
        time.sleep(0.3)
    raise RuntimeError("控制接口未就绪，请检查 systemctl --user status mihomo-proxy。")


def main():
    os.umask(0o077)
    systemctl("show", "--property=Version")
    if not DATA.exists():
        if (CONFIG.exists() or UNIT.exists() or Path("/etc/mihomo/config.yaml").exists()
                or shutil.which("mihomo")):
            raise RuntimeError("检测到已有配置或内核，请使用 ./install.sh 仅安装命令行工具。")
        prepare()
    if not CORE.is_file() or not YAML.is_file():
        raise RuntimeError(f"安装目录不完整，请检查 {DATA}")
    activate()
    ensure_boot_start()


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.CalledProcessError, ValueError, http.client.HTTPException) as exc:
        raise SystemExit(f"Mihomo 安装失败：{exc}") from None
