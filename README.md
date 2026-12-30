# mihomo-proxy

通过 Mihomo REST API 在终端查看连接、测试延迟和切换节点。适用于 Linux，依赖 Bash、GNU coreutils 和 Python 3.7+ 标准库。运行时需要已启用控制接口的 Mihomo。

## 安装与更新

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

在另一台机器上复制或克隆项目后执行同一安装命令，按该设备的策略组和控制接口调整用户配置。Mihomo 核心、订阅与终端代理环境变量由各设备单独管理。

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
