"""从仓库根目录执行 python -m pipeline --help。"""
import argparse
import asyncio
import json
from pathlib import Path
import sys

from .cases_io import CASES, FINAL, replay


def main():
    parser = argparse.ArgumentParser(description="填表式 IR 到 CodeQL 的生成、重放与数据库验证")
    subs = parser.add_subparsers(dest="action", required=True)
    choices = sorted(p.name for p in CASES.iterdir() if (p / "freeze.json").is_file())
    subs.add_parser("list", help="列出已冻结的案例")
    cal = subs.add_parser("calibrate-oracles", help="在本机编译器上校准现有 CISB oracle 判据")
    cal.add_argument("--out", type=Path, required=True, help="校准结果输出目录")
    cal.add_argument("--compilers", nargs="+", default=["gcc", "clang"], help="待测编译器命令")
    gchk = subs.add_parser("gen-checker", help="对已有 PoC 目录读取 CISB 验证配置、微调生成 checker.py 并执行验证")
    gchk.add_argument("batch_dir", type=Path, help="已生成 PoC 的批次目录或单个 hit 目录")
    gchk.add_argument("--compilers", nargs="+", help="显式指定待测编译器（默认按 CISB 配置自动解析）")
    gchk.add_argument("--no-llm", action="store_true", help="仅使用确定性规则适配 oracle，不调用模型")
    for name, help_text in (
        ("preview", "查看首条模型输入"), ("generate", "通过已配置的模型服务生成新查询"),
        ("replay", "离线重放正式 IR 或指定的行"), ("compile", "检查查询编译"),
        ("regress", "在十个已知样例上严格回查"), ("run", "在指定 CodeQL 数据库上运行查询"),
        ("poc", "从查询命中构造自包含可编译/可执行 PoC 并运行 oracle 验证")
    ):
        cmd = subs.add_parser(name, help=help_text)
        cmd.add_argument("case", choices=choices)
        if name != "compile":
            cmd.add_argument("--out", type=Path, required=True, help="本次运行的输出目录")
        if name == "replay":
            cmd.add_argument("--rows", type=Path, help="待重放的 IR JSON")
        if name in ("compile", "regress", "run", "poc"):
            cmd.add_argument("--query", type=Path, help="指定查询包中的 .ql 文件")
        if name in ("run", "poc"):
            cmd.add_argument("--database", type=Path, required=True, help="已构建的 CodeQL 数据库目录")
        if name == "poc":
            cmd.add_argument("--run-dir", type=Path, help="复用已有的查询输出目录（含 rows.json 与 locations.json）")
            cmd.add_argument("--compilers", nargs="+", default=["gcc", "clang"], help="用于编译验证的编译器命令")
            cmd.add_argument("--no-exec", action="store_true", help="仅构造静态可编译目标文件 PoC，跳过模型驱动合成")
        if name == "regress":
            cmd.add_argument("--databases-root", type=Path, help="逐例回归库的根目录")
    args = parser.parse_args()
    if args.action == "list":
        print("\n".join(choices))
        return 0
    if args.action == "calibrate-oracles":
        from .poc import checker
        result = checker.calibrate_oracles(args.out, tuple(args.compilers))
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return int(result["status"] != "passed")
    if args.action == "gen-checker":
        from .poc import workflow
        result = workflow.generate_checkers_for_batch(
            args.batch_dir,
            compilers=tuple(args.compilers) if args.compilers else None,
            use_llm=not args.no_llm,
        )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return int(result["status"] != "passed")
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
    elif args.action == "poc":
        from .poc import workflow
        result = workflow.run_poc_workflow(
            args.case, args.database, args.out,
            run_dir=args.run_dir, query=args.query,
            compilers=tuple(args.compilers), build_exec=not args.no_exec,
        )
    else:
        from . import validation
        query = (args.query or FINAL / f"{case.name}.ql").resolve()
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
