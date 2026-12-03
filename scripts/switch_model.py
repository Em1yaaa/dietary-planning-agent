"""Select a text model and optionally reload the launcher-owned Windows backend."""
import argparse
import os
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.llm import BAILIAN_MODE_FILE, OFFICIAL_MODE, TEXT_PRESETS, bailian_models, bailian_text_mode, text_endpoint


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


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", nargs="?", choices=(*TEXT_PRESETS, "test", "demo", "status"))
    parser.add_argument("--apply", action="store_true", help="reload a running Windows project")
    args = parser.parse_args()
    mode = args.mode
    if mode is None:
        for idx, (preset, model) in enumerate(TEXT_PRESETS.items(), 1):
            print(f"{idx}. {'DeepSeek 官方' if preset == OFFICIAL_MODE else '阿里百炼'} / {model}")
        choice = input("请选择 1 至 4：").strip()
        if choice not in {"1", "2", "3", "4"}:
            parser.exit(1, "已取消切换。\n")
        mode = tuple(TEXT_PRESETS)[int(choice) - 1]
        args.apply = os.name == "nt"
    if mode == "status":
        endpoint = text_endpoint()
        models = bailian_models()
        print(f"已选 {endpoint.platform} / {models.intent}，回复模型 {models.reply}，模式 {bailian_text_mode()}。")
        return
    launcher_env = os.environ.copy()
    endpoint = text_endpoint(mode)
    if not endpoint.api_key:
        parser.exit(1, f"请先在项目根目录 .env.local 填写 {endpoint.key_env}，保存后再次点击。当前模式已保留。\n")
    if args.apply and os.name != "nt":
        parser.exit(1, "--apply 适用于 Windows 一键启动器。其他环境可保存选择后重启服务。\n")
    if os.getenv("BAILIAN_TEXT_MODE") not in (None, "", mode):
        parser.exit(1, "环境变量 BAILIAN_TEXT_MODE 正在固定模型，请先清除该覆盖设置。\n")
    if os.getenv("LLM_PROVIDER", "qwen") != "qwen":
        parser.exit(1, "此项目当前启用了其他 LLM_PROVIDER。使用这些入口时请设为 qwen。\n")
    model = bailian_models(mode).intent
    with switch_lock():
        save_mode(mode)
        print(f"已保存 {endpoint.platform} / {model}。", flush=True)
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
