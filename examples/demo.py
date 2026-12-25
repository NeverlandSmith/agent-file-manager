"""A synthetic CLI round trip. No real download, document or model is read."""
import argparse
import json
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def demo(home, undo):
    inbox, output = home / "下载", home / "交付"
    inbox.mkdir()
    output.mkdir()
    model, copy = inbox / "海风样机.step", inbox / "renamed.bin"
    lamp, master = inbox / "萤火选型.txt", output / "lamp.txt"
    unknown = inbox / "未分类.txt"
    model.write_bytes(b"synthetic model placeholder")
    copy.write_bytes(model.read_bytes())
    master.write_bytes(b"fictional light source")
    lamp.write_bytes(master.read_bytes())
    unknown.write_bytes(b"to be classified")
    original = {p: (p.stat().st_ino, p.read_bytes()) for p in (model, copy, master, lamp, unknown)}
    cfg = json.loads((REPO / "examples/config.example.json").read_text(encoding="utf-8"))
    cfg["rules"].append(dict(cfg["rules"][0], pattern=copy.name))
    cfg.update(downloads=str(inbox), archive=str(home / "文稿/工作项目"),
               originals=[str(output)], recovery=str(home / "文稿/恢复"), min_age=0)
    settings = home / "config.json"
    settings.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    cli = [sys.executable, "-B", "-m", "agent_file_manager", "--config", str(settings)]

    def run(*args):
        return json.loads(subprocess.check_output([*cli, *args, "--json"], cwd=REPO))

    plan = run("plan")
    print("1  预览", [a["op"] for a in plan["actions"]])
    batch = run("apply", "--confirm", plan["plan_id"])["batch"]
    index = Path(cfg["archive"]) / "00 打开项目索引.html"
    if not (model.is_symlink() and copy.is_symlink() and copy.resolve() == model.resolve()
            and model.resolve().name == model.name and lamp.resolve() == master
            and not unknown.is_symlink() and copy.name in index.read_text(encoding="utf-8")):
        raise RuntimeError("演示归档结果异常")
    print("2  海风样机.step + renamed.bin →", model.resolve())
    print("   萤火选型.txt →", master)
    print("   未分类.txt 保留原位")
    if run("plan")["actions"]:
        raise RuntimeError("重复扫描发现待执行操作")
    run("check", "--batch", batch)
    print("3  再次预览 0 项，撤回检查通过")
    if not undo:
        print("   演示目录", home)
        print("   本地索引", index)
        print("   在仓库根目录执行以下命令撤回演示")
        print(shlex.join([*cli, "undo", "--batch", batch]))
        return
    run("undo", "--batch", batch)
    for item, expected in original.items():
        if item.is_symlink() or (item.stat().st_ino, item.read_bytes()) != expected:
            raise RuntimeError("撤回后文件不一致")
    print("4  已撤回，5 份文件的内容与原文件标识均一致")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--undo", action="store_true", help="自动撤回、核验并清理演示目录")
    if parser.parse_args().undo:
        with tempfile.TemporaryDirectory(prefix="afm-demo-") as temp:
            demo(Path(temp).resolve(), True)
    else:
        demo(Path(tempfile.mkdtemp(prefix="afm-demo-")).resolve(), False)
