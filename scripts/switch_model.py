"""Select a text model and optionally reload the launcher-owned Windows backend."""
import argparse
import os
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.llm import (BAILIAN_MODE_FILE, OFFICIAL_MODE, TEXT_PRESETS, bailian_models,
                     bailian_text_mode, text_endpoint)

PLATFORM_LABELS = {"bailian": "阿里百炼", OFFICIAL_MODE: "DeepSeek 官方"}
PRESET_LABELS = {
    "deepseek-v4.1-flash-1017": "DeepSeek V4.1 Flash（1017 稳定快照）",
    "deepseek-v4.1-flash": "DeepSeek V4.1 Flash（浮动版本，缺额度时降级到 1017）",
    "qwen4-max": "Qwen4 Max",
    OFFICIAL_MODE: "DeepSeek 官方 API",
}
# 自检一次真实结构化请求：换模型后最常见的故障是能连通、却返回了解析不了的 JSON
# （qwen4-max 曾因此每轮都提示「本轮未修改菜单」）。
SELF_CHECK_MESSAGE = "今晚想吃得清淡一点，两个人吃"


@contextmanager
def switch_lock():
    BAILIAN_MODE_FILE.parent.mkdir(parents=True, exist_ok=True)
    with BAILIAN_MODE_FILE.with_suffix(".lock").open("a+b") as handle:
        handle.seek(0)
        if os.name == "nt":
            import msvcrt

            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                raise SystemExit("另一次模型切换正在进行，请等待完成。") from None
        else:
            import fcntl

            fcntl.flock(handle, fcntl.LOCK_EX)
        yield  # Closing the file releases the OS lock, including on exceptions.


def save_mode(mode: str) -> None:
    with NamedTemporaryFile(mode="w", dir=BAILIAN_MODE_FILE.parent, delete=False, encoding="ascii") as tmp:
        tmp.write(mode + "\n")
    try:
        os.replace(tmp.name, BAILIAN_MODE_FILE)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def current_mode() -> str:
    try:
        return bailian_text_mode()
    except Exception:  # noqa: BLE001 - 模式文件损坏时也要能正常报错给用户
        return "未知"


def describe(mode: str) -> str:
    endpoint = text_endpoint(mode)
    label = PRESET_LABELS.get(mode, mode)
    return f"{PLATFORM_LABELS.get(endpoint.platform, endpoint.platform)} / {label}"


def verify_mode(mode: str) -> tuple[bool, str]:
    """Run one real structured request so a broken model is caught before it is saved."""
    from app.llm import BailianProvider

    provider = BailianProvider(mode)
    started = time.perf_counter()
    try:
        result, metrics = provider.parse_turn(SELF_CHECK_MESSAGE, {})
    except Exception as exc:  # noqa: BLE001 - 自检只把上游原因原样转述给用户
        return False, str(exc)
    finally:
        provider.http.close()
    elapsed = (time.perf_counter() - started) * 1000
    served = metrics.get("llm_model") or bailian_models(mode).intent
    detail = f"{served} / {elapsed:.0f} ms / 识别为 {result.intent}"
    if metrics.get("llm_failover"):
        detail += f"\n    注意：主模型不可用，实际由备用模型 {served} 作答。"
    return True, detail


def interactive_choice() -> str:
    presets = tuple(TEXT_PRESETS)
    print("可选文本模型：")
    for idx, preset in enumerate(presets, 1):
        mark = "（当前）" if preset == current_mode() else ""
        print(f"  {idx}. {describe(preset)}{mark}")
    try:
        choice = input(f"请选择 1 至 {len(presets)}：").strip()
    except EOFError:
        raise SystemExit("已取消切换。\n") from None
    if not choice.isdigit() or not 1 <= int(choice) <= len(presets):
        raise SystemExit("已取消切换。\n")
    return presets[int(choice) - 1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", nargs="?", choices=(*TEXT_PRESETS, "test", "demo", "status"))
    parser.add_argument("--apply", action="store_true", help="reload a running Windows project")
    parser.add_argument("--skip-check", action="store_true", help="跳过切换前的模型自检")
    args = parser.parse_args()
    mode = args.mode
    if mode is None:
        mode = interactive_choice()
        args.apply = os.name == "nt"
    if mode == "status":
        models = bailian_models()
        print(f"当前：{describe(bailian_text_mode())}")
        print(f"意图模型 {models.intent}，回复模型 {models.reply}，模式 {bailian_text_mode()}。")
        return
    launcher_env = os.environ.copy()
    endpoint = text_endpoint(mode)
    if not endpoint.api_key:
        parser.exit(1, f"切换已取消：请先在项目根目录 .env.local 填写 {endpoint.key_env}，保存后重试。\n"
                       f"当前模型仍是 {describe(current_mode())}。\n")
    if args.apply and os.name != "nt":
        parser.exit(1, "--apply 适用于 Windows 一键启动器。其他环境可保存选择后重启服务。\n")
    if os.getenv("BAILIAN_TEXT_MODE") not in (None, "", mode):
        parser.exit(1, "环境变量 BAILIAN_TEXT_MODE 正在固定模型，请先清除该覆盖设置。\n")
    if os.getenv("LLM_PROVIDER", "qwen") != "qwen":
        parser.exit(1, "此项目当前启用了其他 LLM_PROVIDER。使用这些入口时请设为 qwen。\n")
    model = bailian_models(mode).intent
    if not args.skip_check:
        print(f"正在自检 {describe(mode)} ……", flush=True)
        ok, detail = verify_mode(mode)
        if not ok:
            parser.exit(1, f"切换已取消：模型自检未通过。\n"
                           f"    原因：{detail}\n"
                           f"当前模型仍是 {describe(current_mode())}。\n"
                           f"请检查 .env.local 的 {endpoint.key_env}、模型名和网络；"
                           f"确认可用后重试，或加 --skip-check 强制保存。\n")
        print(f"自检通过：{detail}", flush=True)
    with switch_lock():
        save_mode(mode)
        print(f"已保存 {describe(mode)}（{model}）。", flush=True)
        if args.apply:
            script = Path(__file__).with_name("one_click_start.ps1")
            powershell_dir = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0"
            launcher_env["PSMODULEPATH"] = os.pathsep.join(
                (str(powershell_dir / "Modules"), launcher_env.get("PSMODULEPATH", ""))
            )
            result = subprocess.run([str(powershell_dir / "powershell.exe"), "-NoProfile", "-ExecutionPolicy", "Bypass",
                                     "-File", str(script), "-NoBrowser", "-ReloadModel", model,
                                     "-ModelPlatform", endpoint.platform], env=launcher_env)
            if result.returncode:
                parser.exit(1, "配置已保存，但运行中的服务切换未完成。请查看上方错误并重新启动项目。\n")
        else:
            print("下次启动生效。需要立即应用时，请使用对应的双击入口。")


if __name__ == "__main__":
    main()
