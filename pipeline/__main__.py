"""从仓库根目录执行 python -m pipeline --help。"""
import argparse
import asyncio
import json
from pathlib import Path
import sys

from .cases_io import CASES, replay


def main():
    parser = argparse.ArgumentParser(description="填表式 IR 到 CodeQL 的生成、重放与数据库验证")
    subs = parser.add_subparsers(dest="action", required=True)
    choices = sorted(p.name for p in CASES.iterdir() if (p / "freeze.json").is_file())
    subs.add_parser("list", help="列出已冻结的案例")
    for name, help_text in (
        ("preview", "查看首条模型输入"), ("generate", "通过已配置的模型服务生成新查询"),
        ("replay", "离线重放正式 IR 或指定的行"), ("compile", "检查查询编译"),
        ("regress", "在十个已知样例上严格回查"), ("run", "在指定 CodeQL 数据库上运行查询")
    ):
        cmd = subs.add_parser(name, help=help_text)
        cmd.add_argument("case", choices=choices)
        if name != "compile":
            cmd.add_argument("--out", type=Path, required=True, help="本次运行的输出目录")
        if name == "replay":
            cmd.add_argument("--rows", type=Path, help="待重放的 IR JSON")
        if name in ("compile", "regress", "run"):
            cmd.add_argument("--query", type=Path, help="指定含 query.ql 的查询包中的 QL 文件")
        if name == "run":
            cmd.add_argument("--database", type=Path, required=True, help="已构建的 CodeQL 数据库目录")
        if name == "regress":
            cmd.add_argument("--databases-root", type=Path, help="逐例回归库的根目录")
    args = parser.parse_args()
    if args.action == "list":
        print("\n".join(choices))
        return 0
    case = CASES / args.case
    if args.action in ("preview", "generate"):
        from .generation import driver
        if args.action == "preview":
            driver.preview(case, args.out)
            print(args.out / "preview.json")
            return 0
        result = asyncio.run(driver.generate(case, args.out))
    elif args.action == "replay":
        result = replay(case, args.out, args.rows)
    else:
        from . import validation
        query = (args.query or case / "final/query.ql").resolve()
        if args.action == "regress":
            result = validation.regress(args.case, query, args.out, args.databases_root)
        elif args.action == "compile":
            result = asyncio.run(validation.compile_query(query))
        else:
            result = validation.run_query(query, args.database, args.out)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(result["status"] not in ("passed", "executed"))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, RuntimeError) as exc:
        sys.exit(str(exc))
