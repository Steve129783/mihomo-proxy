# mihomo-proxy

通过 Mihomo REST API 在终端查看连接、测试延迟和切换节点。适用于 Linux，依赖 Bash、GNU coreutils 和 Python 3.7+，订阅写操作另需 PyYAML。运行时需要已启用控制接口的 Mihomo。

## 新设备一键安装

适用于使用 systemd 用户会话的 Linux x86_64 和 ARM64 设备。以普通用户登录，确认设备能访问 GitHub Releases。在仓库页面选择 **Code → HTTPS**，复制克隆地址。将下方的 `<owner>` 替换为仓库所属的用户名或组织名，也可以直接使用复制的完整地址。

```bash
git clone 'https://github.com/<owner>/mihomo-proxy.git'
cd mihomo-proxy
./install.sh --with-mihomo
export PATH="$HOME/.local/bin:$PATH"
proxy sub set
proxy status
```

按提示粘贴 HTTPS 订阅链接。新设备还没有配置 PATH 时，也可直接调用 `~/.local/bin/proxy sub set`。请勿用 sudo 启动安装脚本。Debian/Ubuntu 缺少系统 Python 或 PyYAML 时脚本会调用 sudo 安装依赖。其他发行版请先安装系统 Python 3 和 PyYAML。

安装器从 [Mihomo 官方发布页](https://github.com/MetaCubeX/mihomo/releases/tag/v1.19.36) 下载固定版本，按架构核对 SHA-256，再解压至 `~/.local/share/mihomo-proxy/`。控制接口使用随机生成的本机密钥，配置文件权限为 600。首次订阅前默认直连，首次回滚恢复该状态。再次运行会复用已安装的内核和配置。

### 无人登录开机自启动

`./install.sh --with-mihomo` 会启用并启动用户服务 `mihomo-proxy.service`，确认代理就绪后自动为当前用户启用 systemd 的 Linger。这样设备开机后即可启动 Mihomo，退出 SSH 后也能继续运行。Linger 对该用户的整个 systemd 用户管理器生效，包括其他已启用的用户服务。请确保开机时用户主目录已经可用。

已启用 Linger 时安装器会跳过设置。需要管理员授权时会尝试 sudo。若授权失败，请按提示让管理员启用 Linger，再以普通用户重跑安装命令。通过旧版 `--with-mihomo` 安装的设备也可重跑该命令补齐设置。单独执行 `./install.sh` 只更新 CLI。

依次执行以下命令，预期结果为 `enabled`、`active` 和 `Linger=yes`。

```bash
systemctl --user is-enabled mihomo-proxy.service
systemctl --user is-active mihomo-proxy.service
loginctl show-user "$(id -u)" --property=Linger
```

代理位于 `127.0.0.1:7890`，控制接口位于 `127.0.0.1:9090`。需要当前终端的下载工具走代理时可执行：

```bash
export http_proxy=http://127.0.0.1:7890
export https_proxy="$http_proxy" HTTP_PROXY="$http_proxy" HTTPS_PROXY="$http_proxy"
export no_proxy="localhost,127.0.0.1,::1${no_proxy:+,$no_proxy}"
export NO_PROXY="$no_proxy"
```

## 已有 Mihomo 或仅更新 CLI

在项目目录以使用代理的普通用户执行：

```bash
./install.sh
export PATH="$HOME/.local/bin:$PATH"
proxy status
```

如果登录环境已包含 `~/.local/bin`，可省略第二行。安装器将 `src/proxy.py` 复制为 `~/.local/bin/proxy`，首次安装从 `config.example` 创建 `~/.config/mihomo-proxy/config`。更新时再次执行安装命令会替换同名命令，保留已有配置内容，并将配置权限设为 600。安装后可独立于源码目录运行。

## 设备配置

编辑 `~/.config/mihomo-proxy/config`，每行使用 `名称=值`，值直接填写，无需引号。

- `API_URL` 对应本机 Mihomo 的 `external-controller`，默认使用 `http://127.0.0.1:9090`。如已设置终端代理，请将 `127.0.0.1,localhost` 加入 `NO_PROXY`。
- `API_SECRET` 填写该设备的控制接口密钥。密钥只保存在用户配置中。
- `SELECTOR_GROUP` 填写手动选择组名称。将 `CANDIDATE_GROUP` 设为该组内可选的自动测速组，供列表、测速和自动选择使用。
- `TEST_URL` 指定默认测速地址，`TIMEOUT_MS` 指定超时毫秒数。

在另一台机器上复制或克隆项目后执行同一安装命令，按该设备的策略组和控制接口调整用户配置。Mihomo 核心与终端代理环境变量由各设备单独管理。

## 使用

| 命令 | 用途 |
| --- | --- |
| `proxy` 或 `proxy status` | 显示当前策略与节点 |
| `proxy list` / `proxy list all` | 列出候选组或手动选择组的选项 |
| `proxy test [URL]` | 测试候选节点延迟 |
| `proxy use 香港1` | 按名称选择节点，支持唯一的部分匹配 |
| `proxy auto` | 切回候选组 |
| `proxy connections` / `proxy conn` | 查看活动连接与线路 |
| `proxy help` | 显示帮助 |

节点切换影响新连接，已有下载需重新连接才能使用新线路。

## 订阅管理

首次设置或更换订阅时，在交互式终端运行：

```bash
proxy sub set
```

出现提示后粘贴 HTTPS 订阅链接并回车。输入内容会隐藏。也支持 `proxy sub set 'URL'`，但参数可能出现在终端历史和进程列表中。建议使用隐藏输入。

部分订阅服务按客户端标识返回不同格式。工具先使用 `clash.meta`，遇到无法识别的订阅内容时依次尝试 `mihomo` 和 `clash`。支持 YAML 配置、YAML 节点数组和 Base64 包装的 YAML。若提示返回网页或节点链接列表，请从服务商面板复制 Clash/Mihomo 专用订阅链接。错误信息仅显示格式类别。

| 命令 | 行为 |
| --- | --- |
| `proxy sub status` | 显示订阅主机名、策略组、剩余流量、套餐到期及备份状态，隐藏路径和查询参数 |
| `proxy sub update` | 用已保存的地址重新下载并应用，内容无变化时保留现有备份 |
| `proxy sub rollback` | 恢复上一次的配置及订阅地址，首次设置前的地址状态为未设置 |

`proxy status` 查看当前代理线路。`proxy sub status` 从本机 Mihomo 读取服务商提供的“剩余流量”和“套餐到期”标签，数值反映上次订阅更新时的状态。执行 `proxy sub update` 刷新。没有这些标签时省略相应字段。列表、手动选择和 CLI 测速均跳过这两类标签。Mihomo 自身的后台健康检查仍遵循策略组配置。

### 使用条件

- 订阅写操作依赖 PyYAML。优先使用当前 Python 环境，缺少依赖时自动尝试 `/usr/bin/python3`。Debian/Ubuntu 可安装 `python3-yaml`。
- 在用户配置中，`MIHOMO_CONFIG` 默认指向 `/etc/mihomo/config.yaml`，`MIHOMO_BIN` 默认为 PATH 中的 `mihomo`。请确保配置文件与控制接口属于同一个本机实例，运行用户可读写配置及所在目录，Mihomo 可读取该用户创建的 600 权限文件。
- 支持包含内联 `proxies` 的 Mihomo YAML，最大 16 MiB。提供 `proxy-groups` 或 `rules` 时整段替换对应部分，省略时沿用本机配置。仅提供节点时，工具会刷新手动组和测速组。其他组优先保留仍可用的节点，原节点全部失效时使用新节点列表。仅使用可信来源，规则会影响流量走向。外部 provider 和 Base64 节点列表暂不支持。
- 端口、控制接口、认证、DNS、TUN 等其他字段沿用本机值。写入 YAML 时会重新排版，注释不会保留。

### 策略组匹配

优先匹配配置的手动组名及带前缀的同名组，再检查 MATCH 规则指向的选择组及其唯一的下级选择组。只有一个手动组时直接使用该组。仍有歧义时，按提示把目标组名写入用户配置的 `SELECTOR_GROUP` 后重试。

工具复用手动组中的 url-test 测速组，必要时补充测速组。实际选用的两个组名随订阅保存，可运行 `proxy sub status` 查看。回滚时一并恢复。

### 验证与恢复

工具先检查 YAML、节点、策略组，再调用 `mihomo -t`。通过后使用控制 API 热重载并核对策略组和节点，验证成功才原子替换磁盘配置。验证范围为配置加载和 API 状态，实际线路可通过 `proxy test` 测试。

订阅地址和一份上次配置保存在用户目录 `~/.config/mihomo-proxy/subscription.json`，权限 600，内容为明文。每次成功变更都会替换上一份备份，回滚后再次回滚可切回。更新失败时工具尝试恢复原配置。若操作中断，保留同目录的 `subscription.pending`，下次写操作会先恢复并提示重试。请将这两个文件留在用户配置目录中。
