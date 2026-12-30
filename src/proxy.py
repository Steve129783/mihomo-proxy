#!/usr/bin/env python3
"""Small headless CLI for the local Mihomo controller."""

from __future__ import annotations

import base64
import binascii
import fcntl
import getpass
import http.client
import json
import os
import re
import subprocess
import sys
import tempfile
import warnings
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


CONFIG_PATH = Path.home() / ".config" / "mihomo-proxy" / "config"
DEFAULTS = {
    "MIHOMO_CONFIG": "/etc/mihomo/config.yaml",
    "MIHOMO_BIN": "mihomo",
    "API_URL": "http://127.0.0.1:9090",
    "API_SECRET": "",
    "SELECTOR_GROUP": "节点选择",
    "CANDIDATE_GROUP": "自动选择",
    "TEST_URL": "https://huggingface.co/favicon.ico",
    "TIMEOUT_MS": "15000",
}


def load_config() -> dict[str, str]:
    config = dict(DEFAULTS)
    if CONFIG_PATH.exists():
        for raw_line in CONFIG_PATH.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            config[key.strip()] = value.strip()
    return config


CONFIG = load_config()
API_URL = CONFIG["API_URL"].rstrip("/")
SELECTOR_GROUP = CONFIG["SELECTOR_GROUP"]
CANDIDATE_GROUP = CONFIG["CANDIDATE_GROUP"]


def api(path: str, method: str = "GET", payload: dict | None = None, timeout: float = 25) -> dict:
    body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Accept": "application/json"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if CONFIG.get("API_SECRET"):
        headers["Authorization"] = f"Bearer {CONFIG['API_SECRET']}"
    request = urllib.request.Request(API_URL + path, data=body, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            data = response.read()
            return json.loads(data) if data else {}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")
        raise RuntimeError(f"Mihomo API HTTP {exc.code}: {detail or exc.reason}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"无法连接 Mihomo API {API_URL}: {exc.reason}") from exc


def proxy_path(name: str) -> str:
    return "/proxies/" + urllib.parse.quote(name, safe="")


def get_all_proxies() -> dict:
    return api("/proxies").get("proxies", {})


def normalize(name: str) -> str:
    return "".join(char for char in name.casefold() if not char.isspace())


PLAN_INFO = re.compile(r"^\s*(剩余流量|套餐到期)\s*[:：]\s*(\S.*)$")


def node_choices(group: dict) -> list[str]:
    return [name for name in group.get("all", []) if not PLAN_INFO.match(name)]


def show_plan_info() -> None:
    try:
        proxies = get_all_proxies()
    except (RuntimeError, OSError, ValueError):
        print("套餐信息：暂时无法读取 Mihomo 节点列表")
        return
    for name in proxies:
        match = PLAN_INFO.match(name)
        if match:
            print(f"{match[1]}：{match[2]}")


def resolve_choice(name: str) -> str:
    selector = api(proxy_path(SELECTOR_GROUP))
    choices = node_choices(selector)
    if name in choices:
        return name

    target = normalize(name)
    exact = [choice for choice in choices if normalize(choice) == target]
    if len(exact) == 1:
        return exact[0]

    partial = [choice for choice in choices if target and target in normalize(choice)]
    if len(partial) == 1:
        return partial[0]
    if partial:
        raise RuntimeError("节点名称不唯一，可选：" + "、".join(partial))
    raise RuntimeError(f"找不到节点“{name}”。先运行 proxy list 或 proxy list all。")


def current_chain(proxies: dict, start: str) -> list[str]:
    chain: list[str] = []
    seen: set[str] = set()
    name = start
    while name and name not in seen:
        chain.append(name)
        seen.add(name)
        item = proxies.get(name, {})
        next_name = item.get("now") if item.get("all") else None
        if not next_name or next_name == name:
            break
        name = next_name
    return chain


def cmd_status() -> None:
    configs = api("/configs")
    proxies = get_all_proxies()
    selector = proxies.get(SELECTOR_GROUP)
    if not selector:
        if not STATE.exists() and CONFIG["MIHOMO_CONFIG"] == str(Path.home() / ".local/share/mihomo-proxy/config.yaml"):
            print("Mihomo 已就绪，请运行 proxy sub set 设置订阅。")
            return
        raise RuntimeError(f"找不到策略组“{SELECTOR_GROUP}”")
    selected = selector.get("now", "未知")
    chain = current_chain(proxies, selected)
    print(f"Mihomo:    在线 ({API_URL})")
    print(f"模式:      {configs.get('mode', '未知')}")
    print(f"代理端口:  127.0.0.1:{configs.get('mixed-port', '未知')}")
    print(f"策略组:    {SELECTOR_GROUP}")
    print(f"当前选择:  {selected}")
    print(f"实际节点:  {' -> '.join(chain) if chain else selected}")


def last_delay(item: dict) -> int | None:
    history = item.get("history") or []
    if not history:
        return None
    return history[-1].get("delay")


def cmd_list(show_all: bool = False) -> None:
    proxies = get_all_proxies()
    group_name = SELECTOR_GROUP if show_all else CANDIDATE_GROUP
    group = proxies.get(group_name)
    if not group:
        raise RuntimeError(f"找不到策略组“{group_name}”")
    names = node_choices(group)
    current = group.get("now") or "未知"
    if PLAN_INFO.match(current):
        current = "当前选中套餐信息，请重新选择节点"
    print(f"{group_name}（当前：{current}）")
    for index, name in enumerate(names, 1):
        item = proxies.get(name, {})
        delay = last_delay(item)
        delay_text = f"{delay} ms" if delay else "未测速"
        alive = item.get("alive")
        state = "可用" if alive is True else "不可用" if alive is False else ""
        suffix = f"  {state}" if state else ""
        print(f"{index:>2}. {name:<24} {delay_text:>9}{suffix}")


def cmd_test(test_url: str | None = None) -> None:
    timeout_ms = int(CONFIG.get("TIMEOUT_MS", "15000"))
    url = test_url or CONFIG["TEST_URL"]
    proxies = get_all_proxies()
    group = proxies.get(CANDIDATE_GROUP, {})
    candidates = node_choices(group)
    if not candidates:
        raise RuntimeError("测速组中没有可测试的节点。")
    params = urllib.parse.urlencode({"url": url, "timeout": timeout_ms})
    path = "/group/" + urllib.parse.quote(CANDIDATE_GROUP, safe="") + "/delay?" + params
    print(f"正在测试 {CANDIDATE_GROUP}，目标：{url}")
    timeout = timeout_ms / 1000 + 10
    if len(candidates) == len(group["all"]):
        results = api(path, timeout=timeout)
    else:
        # The group endpoint probes every member, including subscription labels.
        def measure(name: str) -> int | None:
            try:
                return api(proxy_path(name) + "/delay?" + params, timeout=timeout).get("delay")
            except (RuntimeError, OSError, ValueError, http.client.HTTPException):
                return None

        with ThreadPoolExecutor(max_workers=12) as pool:
            delays = pool.map(measure, candidates)
            results = {name: delay for name, delay in zip(candidates, delays) if delay}
    for name, delay in sorted(results.items(), key=lambda item: item[1]):
        print(f"{name:<24} {delay:>5} ms")
    missing = [name for name in candidates if name not in results]
    for name in missing:
        print(f"{name:<24}  超时/失败")


def switch_to(requested: str) -> None:
    selected = resolve_choice(requested)
    api(proxy_path(SELECTOR_GROUP), method="PUT", payload={"name": selected})
    print(f"已切换：{SELECTOR_GROUP} -> {selected}")
    print("提示：已建立的连接仍使用旧节点；下载任务需要重新连接才能生效。")


def cmd_connections() -> None:
    connections = api("/connections").get("connections", [])
    if not connections:
        print("当前没有活动连接。")
        return
    chain_counts: Counter[str] = Counter()
    for connection in connections:
        chain = " -> ".join(connection.get("chains", [])) or "未知"
        chain_counts[chain] += 1
    print(f"活动连接：{len(connections)}")
    print("按线路汇总：")
    for chain, count in chain_counts.most_common():
        print(f"  {count:>3}  {chain}")
    print("\n下载量最大的连接：")
    ordered = sorted(connections, key=lambda item: item.get("download", 0), reverse=True)
    for connection in ordered[:20]:
        metadata = connection.get("metadata", {})
        host = metadata.get("host") or metadata.get("destinationIP") or "未知"
        port = metadata.get("destinationPort")
        chain = " -> ".join(connection.get("chains", [])) or "未知"
        downloaded = connection.get("download", 0) / (1024 * 1024)
        destination = f"{host}:{port}" if port else host
        print(f"  {destination:<42} {downloaded:>9.1f} MiB  {chain}")


STATE = CONFIG_PATH.with_name("subscription.json")
PENDING = CONFIG_PATH.with_name("subscription.pending")
MAX_DOWNLOAD = 16 * 1024 * 1024


def load_yaml_module():
    try:
        import yaml
        return yaml
    except ImportError:
        system = Path("/usr/bin/python3")
        if system.exists() and not system.samefile(sys.executable):
            os.execv(str(system), [str(system), *sys.argv])
        raise RuntimeError("订阅更新需要 PyYAML，请安装 python3-yaml。") from None


class SecureRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl).scheme != "https":
            raise RuntimeError("已拒绝非 HTTPS 重定向。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download_subscription(url: str, user_agent: str) -> bytes:
    try:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username is not None:
            raise RuntimeError("请输入完整的 HTTPS 订阅地址。")
        request = urllib.request.Request(url, headers={"User-Agent": user_agent})
        with urllib.request.build_opener(SecureRedirect).open(request, timeout=30) as response:
            data = response.read(MAX_DOWNLOAD + 1)
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"订阅下载失败，HTTP {exc.code}。") from None
    except (OSError, ValueError, http.client.HTTPException):
        raise RuntimeError("订阅下载失败，请检查地址、网络和证书。") from None
    if len(data) > MAX_DOWNLOAD:
        raise RuntimeError("订阅超过 16 MiB。")
    return data


class SubscriptionFormatError(RuntimeError):
    """The server may offer a different format to another client."""


def parse_subscription(data: bytes) -> dict:
    yaml = load_yaml_module()
    if data.startswith(b"\xef\xbb\xbf"):
        data = data[3:]
    data = data.strip()
    if not data:
        raise SubscriptionFormatError("订阅返回空内容")
    # Some endpoints wrap the whole document, including YAML, in Base64.
    if b":" not in data:
        compact = b"".join(data.split())
        try:
            decoded = base64.b64decode(compact + b"=" * (-len(compact) % 4),
                                       altchars=b"-_", validate=True)
        except binascii.Error:
            decoded = b""
        if b"://" in decoded or b"proxies:" in decoded:
            data = decoded.strip()
    if data.startswith(b"<"):
        raise SubscriptionFormatError("订阅返回网页，请检查登录或验证要求")
    if data[:64].partition(b"://")[0].isalnum() and b"://" in data[:64]:
        raise SubscriptionFormatError("订阅返回节点链接列表，请选择 Clash/Mihomo 格式")
    try:
        remote = yaml.safe_load(data)
    except (yaml.YAMLError, ValueError, RecursionError):
        raise SubscriptionFormatError("订阅 YAML 解析失败") from None
    if isinstance(remote, list):
        remote = {"proxies": remote}
    if not isinstance(remote, dict) or not {"proxies", "proxy-providers"}.intersection(remote):
        raise SubscriptionFormatError("响应缺少 proxies，请检查订阅格式或有效期")
    return remote


def fetch_subscription(url: str) -> dict:
    errors = []
    for agent in ("clash.meta", "mihomo", "clash"):
        try:
            return parse_subscription(download_subscription(url, agent))
        except SubscriptionFormatError as exc:
            if str(exc) not in errors:
                errors.append(str(exc))
    raise RuntimeError("未取得可用订阅：" + "；".join(errors))


def adapt_groups(config: dict, old_names: set, nodes_only: bool) -> tuple:
    groups = config.setdefault("proxy-groups", [])
    if not isinstance(groups, list) or not all(
        isinstance(g, dict) and isinstance(g.get("name"), str)
        and isinstance(g.get("proxies", []), list) for g in groups
    ):
        raise RuntimeError("订阅策略组格式无效。")
    names = [node["name"] for node in config["proxies"]]
    by_name = {g["name"]: g for g in groups}
    if nodes_only:
        # A node-only feed has no replacement for references to expired nodes.
        for group in groups:
            members = group.get("proxies", [])
            if any(n in old_names and n not in names for n in members):
                retained = [n for n in members if n not in old_names]
                matching = [n for n in members if n in names]
                group["proxies"] = retained + (matching or names)

    selectors = {g["name"]: g for g in groups if g.get("type") == "select"}
    selector = selectors.get(SELECTOR_GROUP)
    if not selector:
        # Decorations such as country flags and spaces vary by subscription.
        matches = [g for name, g in selectors.items()
                   if normalize(name).endswith(normalize(SELECTOR_GROUP))]
        if len(matches) == 1:
            selector = matches[0]
    if not selector:
        for rule in config.get("rules", []):
            if isinstance(rule, str) and rule.strip().startswith("MATCH,"):
                target = selectors.get(rule.split(",")[1].strip())
                if target:
                    nested = [selectors[n] for n in target.get("proxies", []) if n in selectors]
                    selector = nested[0] if len(nested) == 1 else target
                break
    if not selector and len(selectors) == 1:
        selector = next(iter(selectors.values()))
    if not selector and selectors:
        choices = "、".join(str(n).replace("\n", " ") for n in selectors)
        raise RuntimeError(f"请在用户配置中指定 SELECTOR_GROUP，可选组：{choices}")
    if not selector:
        if groups or SELECTOR_GROUP in names:
            raise RuntimeError("订阅缺少可用的 select 手动策略组。")
        selector = {"name": SELECTOR_GROUP, "type": "select", "proxies": names.copy()}
        groups.append(selector)
        config.setdefault("rules", [f"MATCH,{SELECTOR_GROUP}"])

    members = selector.setdefault("proxies", [])
    auto_groups = {name: g for name, g in by_name.items()
                   if g.get("type") == "url-test" and
                   (g.get("proxies") or g.get("include-all") or g.get("include-all-proxies"))}
    auto = next((n for n in members if n in auto_groups), None)
    if CANDIDATE_GROUP in auto_groups and (CANDIDATE_GROUP in members or not auto):
        auto = CANDIDATE_GROUP
    if not auto and len(auto_groups) == 1:
        auto = next(iter(auto_groups))
    if not auto:
        auto = CANDIDATE_GROUP
        while auto in by_name or auto in names or auto == selector["name"]:
            auto += "-auto"
        groups.append({"name": auto, "type": "url-test", "proxies": names.copy(),
                       "url": CONFIG["TEST_URL"], "interval": 300, "lazy": True})
    if nodes_only:
        for group in (selector, auto_groups.get(auto)):
            if group:
                entries = group.get("proxies", [])
                entries[:] = [n for n in entries if n not in old_names and n not in names] + names
    if not any(n in names for n in members) and not selector.get("include-all") and not selector.get("include-all-proxies"):
        members.extend(names)
    if auto not in members:
        members.append(auto)
    return selector["name"], auto


def merge_subscription(current: str, remote: dict) -> tuple:
    yaml = load_yaml_module()
    try:
        local = yaml.safe_load(current)
    except (yaml.YAMLError, ValueError, RecursionError):
        raise RuntimeError("无法解析本机配置 YAML。") from None
    if not isinstance(local, dict):
        raise RuntimeError("本机配置必须是 Mihomo YAML 映射。")
    if remote.get("proxy-providers") or remote.get("rule-providers"):
        raise RuntimeError("当前只支持内联订阅，无法导入外部 provider。")
    nodes = remote.get("proxies")
    if not isinstance(nodes, list) or not nodes or not all(
        isinstance(node, dict) and isinstance(node.get("name"), str) and node["name"]
        for node in nodes
    ):
        raise RuntimeError("订阅缺少有效的内联节点。")
    if len({node["name"] for node in nodes}) != len(nodes):
        raise RuntimeError("订阅中存在重名节点。")
    old_names = {node["name"] for node in local.get("proxies", [])}
    local["proxies"] = nodes
    for field in ("proxy-groups", "rules"):
        if field in remote:
            if not isinstance(remote[field], list) or not remote[field]:
                raise RuntimeError(f"订阅中的 {field} 必须为非空列表。")
            local[field] = remote[field]
    pair = adapt_groups(local, old_names, "proxy-groups" not in remote)
    if not local.get("rules"):
        local["rules"] = [f"MATCH,{pair[0]}"]
    return yaml.safe_dump(local, allow_unicode=True, sort_keys=False), pair


def atomic_write(path: Path, text: str) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8",
                                     delete=False) as temp:
        try:
            temp.write(text)
            temp.flush()
            os.fsync(temp.fileno())
            temp.close()
            os.replace(temp.name, path)
        finally:
            if os.path.exists(temp.name):
                os.unlink(temp.name)


def validate_config(path: Path, content: str) -> None:
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".yaml", mode="w",
                                     encoding="utf-8") as candidate:
        candidate.write(content)
        candidate.flush()
        try:
            subprocess.run([CONFIG["MIHOMO_BIN"], "-t", "-d", str(path.parent),
                            "-f", candidate.name], check=True, timeout=45,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            raise RuntimeError("Mihomo 配置校验失败，请检查节点、规则和 MIHOMO_BIN。") from None


def reload_config(content: str, pair: tuple) -> None:
    selector, candidate = pair
    expected = load_yaml_module().safe_load(content)
    api("/configs?force=true", method="PUT", payload={"payload": content}, timeout=45)
    api("/configs")
    proxies = get_all_proxies()
    if not expected.get("proxies") and not expected.get("proxy-groups"):
        return
    if any(node["name"] not in proxies for node in expected.get("proxies", [])):
        raise RuntimeError("重载后节点列表不完整。")
    if (candidate not in proxies.get(selector, {}).get("all", [])
            or not proxies.get(candidate, {}).get("all")):
        raise RuntimeError("重载后未找到可用策略组。")


def read_state(path: Path) -> dict:
    state = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(state, dict) or not isinstance(state.get("url"), str):
        raise RuntimeError("订阅状态文件格式异常。")
    return state


def restore_pending(path: Path) -> None:
    try:
        pending = read_state(PENDING)
        if pending["path"] != str(path):
            raise RuntimeError("配置路径已更改。")
        original = pending["previous_config"]
        atomic_write(path, original)
        api("/configs?force=true", method="PUT", payload={"payload": original}, timeout=45)
        api("/configs")
        PENDING.unlink()
    except Exception:
        raise RuntimeError("恢复未完成，请检查 Mihomo API 和配置权限，修复后重试。") from None


def apply_config(path: Path, old: str, new: str, state: dict, url: str, pair: tuple) -> None:
    validate_config(path, new)
    try:
        api("/configs")
    except Exception:
        raise RuntimeError("无法访问本机控制接口，请检查 API_URL 和 API_SECRET。") from None
    if path.read_bytes() != old.encode():
        raise RuntimeError("配置已被其他程序更新，请重试。")
    # 提交前保留原配置。中途退出时，下次写操作会先恢复。
    pending = dict(path=str(path), url=url, previous_url=state["url"], previous_config=old,
                   groups=pair, previous_groups=state.get("groups", [SELECTOR_GROUP, CANDIDATE_GROUP]),
                   preferences=[SELECTOR_GROUP, CANDIDATE_GROUP])
    atomic_write(PENDING, json.dumps(pending, ensure_ascii=False))
    try:
        reload_config(new, pair)
        atomic_write(path, new)
        os.replace(PENDING, STATE)
    except (Exception, KeyboardInterrupt):
        if PENDING.exists():
            restore_pending(path)
            raise RuntimeError("更新失败，已恢复原配置。") from None
        raise


def subscription(args: list[str]) -> None:
    if not args or args[0] not in ("set", "update", "status", "rollback") or (
        len(args) > 1 and not (args[0] == "set" and len(args) == 2)
    ):
        raise RuntimeError("用法：proxy sub set [URL] | update | status | rollback")
    action = args[0]
    try:
        if action != "status":
            load_yaml_module()
        CONFIG_PATH.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        lock = os.open(CONFIG_PATH.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            run_subscription(action, args[1:])
        finally:
            os.close(lock)
    except BlockingIOError:
        raise RuntimeError("另一个订阅操作正在进行。") from None
    except (EOFError, KeyboardInterrupt, getpass.GetPassWarning):
        raise RuntimeError("输入已取消或终端无法隐藏输入。") from None
    except RuntimeError:
        raise
    except Exception:
        raise RuntimeError("订阅操作失败，请检查配置格式、路径和文件权限。") from None


def run_subscription(action: str, args: list[str]) -> None:
    state = read_state(STATE) if STATE.exists() else {"url": ""}
    old_url = state["url"]
    if action == "status":
        host = urllib.parse.urlsplit(old_url).hostname
        print("订阅：" + (f"https://{host}/***" if host else "未设置"))
        print("回滚备份：" + ("可用" if "previous_config" in state else "无"))
        if state.get("groups"):
            print("手动组：{}，测速组：{}".format(*state["groups"]))
        show_plan_info()
        if PENDING.exists():
            print("上次操作中断，下次写操作将先恢复。")
        return
    path = Path(CONFIG["MIHOMO_CONFIG"]).expanduser().resolve(strict=True)
    if state.get("path", str(path)) != str(path):
        raise RuntimeError("订阅记录绑定了其他配置文件，请检查 MIHOMO_CONFIG。")
    if PENDING.exists():
        restore_pending(path)
        raise RuntimeError("上次操作已恢复，请重新执行命令。")
    old = path.read_bytes().decode("utf-8")
    if action == "rollback":
        if "previous_config" not in state:
            raise RuntimeError("没有可回滚的备份。")
        new = state["previous_config"]
        url = state["previous_url"]
        pair = state.get("previous_groups", [SELECTOR_GROUP, CANDIDATE_GROUP])
    else:
        url = old_url
        if action == "set":
            with warnings.catch_warnings():
                warnings.simplefilter("error", getpass.GetPassWarning)
                url = args[0] if args else getpass.getpass("订阅地址（隐藏输入）：").strip()
        if not url:
            raise RuntimeError("请先使用 proxy sub set 设置订阅。")
        new, pair = merge_subscription(old, fetch_subscription(url))
        if new == old and old_url == url:
            print("订阅配置无变化。")
            return
    apply_config(path, old, new, state, url, pair)
    print(f"手动组：{pair[0]}，测速组：{pair[1]}")
    print("已回滚配置和订阅地址。" if action == "rollback" else "订阅已更新并完成热重载。")


def show_help() -> None:
    print(
        """用法：
  proxy status             查看当前策略和实际节点
  proxy list               查看默认候选节点及最近延迟
  proxy list all           查看节点选择组的全部选项
  proxy test               针对配置中的地址实时测速
  proxy test <URL>         针对指定地址实时测速
  proxy use <节点名>       动态切换到 list 中的节点
  proxy auto               恢复自动选择
  proxy connections        查看活动连接实际所走线路
  proxy sub set [URL]      设置订阅（省略地址时隐藏输入）
  proxy sub update         更新当前订阅
  proxy sub status         查看订阅、剩余流量、套餐到期及备份状态
  proxy sub rollback       恢复上次配置与订阅地址
  proxy help               显示本帮助

示例：
  proxy use 香港1
  proxy use 日本 1
  proxy test
"""
    )


def main() -> int:
    global SELECTOR_GROUP, CANDIDATE_GROUP
    args = sys.argv[1:]
    command = args[0].casefold() if args else "status"
    try:
        if command in ("status", "list", "test", "use", "auto") and STATE.exists():
            state = read_state(STATE)
            preferences = state.get("preferences")
            if preferences == [SELECTOR_GROUP, CANDIDATE_GROUP] and state.get("groups"):
                SELECTOR_GROUP, CANDIDATE_GROUP = state["groups"]
        if command == "status":
            cmd_status()
        elif command == "list":
            cmd_list(len(args) > 1 and args[1].casefold() == "all")
        elif command == "test":
            cmd_test(args[1] if len(args) > 1 else None)
        elif command == "sub":
            subscription(args[1:])
        elif command == "use":
            if len(args) < 2:
                raise RuntimeError("用法：proxy use <节点名>")
            switch_to(" ".join(args[1:]))
        elif command == "auto":
            switch_to(CANDIDATE_GROUP)
        elif command in {"connections", "conn"}:
            cmd_connections()
        elif command in {"help", "-h", "--help"}:
            show_help()
        else:
            raise RuntimeError(f"未知命令：{command}。运行 proxy help 查看用法。")
    except (RuntimeError, ValueError, json.JSONDecodeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
