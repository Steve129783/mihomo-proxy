#!/usr/bin/env python3
"""Small headless CLI for the local Mihomo controller."""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path


CONFIG_PATH = Path.home() / ".config" / "mihomo-proxy" / "config"
DEFAULTS = {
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


def resolve_choice(name: str) -> str:
    selector = api(proxy_path(SELECTOR_GROUP))
    choices = selector.get("all", [])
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
    names = group.get("all", [])
    print(f"{group_name}（当前：{group.get('now', '未知')}）")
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
    candidates = group.get("all", [])
    params = urllib.parse.urlencode({"url": url, "timeout": timeout_ms})
    path = "/group/" + urllib.parse.quote(CANDIDATE_GROUP, safe="") + "/delay?" + params
    print(f"正在测试 {CANDIDATE_GROUP}，目标：{url}")
    results = api(path, timeout=timeout_ms / 1000 + 10)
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
  proxy help               显示本帮助

示例：
  proxy use 香港1
  proxy use 日本 1
  proxy test
"""
    )


def main() -> int:
    args = sys.argv[1:]
    command = args[0].casefold() if args else "status"
    try:
        if command == "status":
            cmd_status()
        elif command == "list":
            cmd_list(len(args) > 1 and args[1].casefold() == "all")
        elif command == "test":
            cmd_test(args[1] if len(args) > 1 else None)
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
