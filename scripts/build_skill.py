"""Build the standalone skill from an explicit list of public files."""
import argparse
import io
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


ROOT = Path(__file__).resolve().parents[1]
FILES = (
    "SKILL.md",
    "agents/openai.yaml",
    "LICENSE",
    "scripts/organize.py",
    "agent_file_manager/__init__.py",
    "agent_file_manager/archive.py",
    "agent_file_manager/config.py",
    "agent_file_manager/index.py",
    "agent_file_manager/plan.py",
    "agent_file_manager/recovery.py",
    "agent_file_manager/scan.py",
    "agent_file_manager/setup.py",
    "agent_file_manager/transaction.py",
)


def build(destination):
    # Prepare every entry before creating the output. Never traverse the tree.
    data = io.BytesIO()
    with ZipFile(data, "w") as bundle:
        for name in FILES:
            source = ROOT / name
            if source.resolve(strict=True) != source or not source.is_file():
                raise ValueError(f"打包来源必须是普通文件，路径中不能有符号链接 {name}")
            info = ZipInfo("agent-file-manager/" + name, (1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = 0o100644 << 16
            bundle.writestr(info, source.read_bytes(), compress_type=ZIP_DEFLATED)
    with destination.open("xb") as output:
        output.write(data.getbuffer())


def main():
    parser = argparse.ArgumentParser(description="生成可交给 AI 的独立技能包")
    parser.add_argument("destination", type=Path, help="新 ZIP 文件路径，父目录需已存在")
    args = parser.parse_args()
    try:
        build(args.destination)
    except (OSError, ValueError, RuntimeError) as error:
        parser.error(str(error))
    print(args.destination)


if __name__ == "__main__":
    main()
