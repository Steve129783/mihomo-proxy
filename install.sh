#!/usr/bin/env bash
set -euo pipefail

project=$(cd -- "$(dirname -- "$0")" && pwd)
bin_dir="$HOME/.local/bin"
config_dir="$HOME/.config/mihomo-proxy"
config="$config_dir/config"
target="$bin_dir/proxy"

if [[ $# -gt 1 || ( $# -eq 1 && $1 != --with-mihomo ) ]]; then
    echo "用法：./install.sh [--with-mihomo]" >&2
    exit 2
fi
if [[ ${1:-} == --with-mihomo ]]; then
    if (( EUID == 0 )); then
        echo "请以普通用户运行，服务由 systemd --user 管理。" >&2
        exit 1
    fi
    if ! /usr/bin/python3 -B -c 'import yaml' 2>/dev/null; then
        if ! command -v apt-get >/dev/null || ! command -v sudo >/dev/null; then
            echo "请先为 /usr/bin/python3 安装 Python 3 和 PyYAML。" >&2
            exit 1
        fi
        sudo apt-get install -y python3 python3-yaml ca-certificates
    fi
    /usr/bin/python3 -B "$project/src/bootstrap.py"
fi

python3 -B "$project/src/proxy.py" help >/dev/null
mkdir -p "$bin_dir" "$config_dir"
for path in "$target" "$config"; do
    if [[ -L "$path" || ( -e "$path" && ! -f "$path" ) ]]; then
        echo "安装目标必须是普通文件或尚未创建：$path" >&2
        exit 1
    fi
done

# 在目标文件系统中准备副本，避免更新中断时留下半个脚本。
staged_bin=$(mktemp "$bin_dir/.proxy.XXXXXXXX")
staged_config=''
cleanup() {
    rm -f -- "$staged_bin"
    if [[ -n "$staged_config" ]]; then
        rm -f -- "$staged_config"
    fi
}
trap cleanup EXIT
install -m 755 "$project/src/proxy.py" "$staged_bin"
if [[ ! -e "$config" ]]; then
    staged_config=$(mktemp "$config_dir/.config.XXXXXXXX")
    install -m 600 "$project/config.example" "$staged_config"
    # 并发安装时只允许首个进程创建配置。
    ln -T "$staged_config" "$config" || [[ -f "$config" && ! -L "$config" ]]
fi
chmod 600 "$config"
mv -fT "$staged_bin" "$target"
printf '已安装 %s\n用户配置 %s\n' "$target" "$config"
if [[ ${1:-} == --with-mihomo ]]; then
    echo 'Mihomo 已就绪。执行 ~/.local/bin/proxy sub set 输入订阅。'
fi
