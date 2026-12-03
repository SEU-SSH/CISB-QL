"""Step 2a: Recover TU build flags from src.zip and extract standalone full-function PoC context."""
from pathlib import Path
import re
import subprocess
import zipfile

import clang.cindex as ci

LIBCLANG_CANDIDATES = (
    "/usr/lib/llvm-18/lib/libclang.so.1",
    "/usr/lib/x86_64-linux-gnu/libclang-18.so.1",
)
for _cand in LIBCLANG_CANDIDATES:
    if Path(_cand).is_file():
        try:
            ci.Config.set_library_file(_cand)
        except Exception:
            pass
        break

DECL_KINDS = {
    ci.CursorKind.STRUCT_DECL, ci.CursorKind.UNION_DECL, ci.CursorKind.ENUM_DECL,
    ci.CursorKind.TYPEDEF_DECL, ci.CursorKind.VAR_DECL, ci.CursorKind.FUNCTION_DECL,
}
LIBC_NAMES = {
    "malloc", "calloc", "realloc", "free", "memset", "memcpy", "memmove", "memcmp",
    "strlen", "strcpy", "strncpy", "strcmp", "strncmp", "snprintf", "vsnprintf",
    "printf", "fprintf", "sprintf", "puts", "fputs", "fwrite", "fread", "fopen", "fclose",
    "exit", "_exit", "abort", "atoi", "atol", "strtol", "strtoul", "_setjmp", "setjmp", "longjmp",
    "__assert_fail", "errno", "__errno_location",
}
IDENT_RE = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")
INC_RE = re.compile(r'^\s*#\s*include\s*([<"])([^>"]+)[>"]', re.M)


def unpack_sources(db_dir, dest_dir):
    """Extract non-system source files from `<db_dir>/src.zip` once into `dest_dir`."""
    dest_dir = Path(dest_dir)
    marker = dest_dir / ".unpacked"
    if marker.is_file():
        return dest_dir
    dest_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(Path(db_dir) / "src.zip") as zf:
        for name in zf.namelist():
            if name.startswith("usr/") or name.endswith("/"):
                continue
            out = dest_dir / name
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(zf.read(name))
    marker.write_text("ok\n", encoding="utf-8")
    return dest_dir


def _remap(path_str, src_root):
    return str(Path(src_root) / path_str.lstrip("/"))


def _infer_compiler_cwd(argv, tu_local):
    """Infer compiler working directory inside `src_root` by matching relative source path in `argv`."""
    tu_local = Path(tu_local)
    tu_parts = tu_local.parts
    for a in reversed(argv):
        if a.endswith((".c", ".cc", ".cpp", ".cxx")) and not a.startswith("-"):
            if not a.startswith("/"):
                rel_parts = Path(a).parts
                if len(rel_parts) <= len(tu_parts) and tu_parts[-len(rel_parts):] == rel_parts:
                    return Path(*tu_parts[:-len(rel_parts)])
    return tu_local.parent


def _resolve_inc_arg(val, src_root, compiler_cwd):
    if val.startswith("/"):
        return _remap(val, src_root) if not val.startswith("/usr") else val
    cand = (Path(compiler_cwd) / val).resolve()
    return str(cand) if cand.exists() else val


def _extract_recorded_flags(argv, src_root, tu_local=None):
    """Extract portable preprocessor/language flags (-I, -D, -U, -std) from recorded compiler args."""
    compiler_cwd = _infer_compiler_cwd(argv, tu_local) if tu_local else Path(src_root)
    flags = []
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in ("-I", "-D", "-U", "-include") and i + 1 < len(argv):
            val = argv[i + 1]
            if a in ("-I", "-include"):
                val = _resolve_inc_arg(val, src_root, compiler_cwd)
            if a == "-include":
                flags.extend(["-include", val])
            else:
                flags.append(f"{a}{val}")
            i += 2
            continue
        if a.startswith("-I") and len(a) > 2:
            p = _resolve_inc_arg(a[2:], src_root, compiler_cwd)
            flags.append("-I" + p)
        elif a.startswith(("-D", "-U")) and len(a) > 2:
            flags.append(a)
        elif a.startswith("-std="):
            flags.append(a)
        i += 1
    seen, out = set(), []
    for f in flags:
        if f not in seen:
            seen.add(f)
            out.append(f)
    return out


def _syntax_ok(cc, tu_local, flags):
    proc = subprocess.run([cc, "-fsyntax-only", *flags, str(tu_local)], capture_output=True, text=True)
    return proc.returncode == 0, proc.stderr


def _infer_include_flags(tu_local, repo_root):
    """Resolve `#include` directories inside `repo_root` when database used buildMode: none."""
    repo_root = Path(repo_root)
    all_headers = {}
    for hp in repo_root.rglob("*.h"):
        rel = hp.relative_to(repo_root).as_posix()
        all_headers.setdefault(hp.name, []).append((rel, hp.parent))

    def score_dir(d):
        rel = d.relative_to(repo_root).as_posix()
        penalty = sum(k in rel.split("/") for k in ("test", "tests", "linux-kernel", "example", "examples"))
        return (penalty, len(rel.split("/")), rel)

    inc_dirs, visited_files = [tu_local.parent], set()
    dir_set = {tu_local.parent}
    queue = [tu_local]

    while queue:
        cur = queue.pop(0)
        if cur in visited_files or not cur.is_file():
            continue
        visited_files.add(cur)
        txt = cur.read_text(encoding="utf-8", errors="replace")
        for kind, target in INC_RE.findall(txt):
            if kind == "<" and (
                (Path("/usr/include") / target).is_file()
                or (Path("/usr/include/x86_64-linux-gnu") / target).is_file()
                or target in ("stddef.h", "stdint.h", "stdarg.h", "stdbool.h", "limits.h", "float.h")
            ):
                continue
            resolved = None
            for d in ([cur.parent] if kind == '"' else []) + inc_dirs:
                cand = d / target
                if cand.is_file():
                    resolved = cand
                    break
            if resolved is not None:
                queue.append(resolved)
                continue
            sub_matches = (
                [hp for hp in repo_root.rglob(target) if hp.is_file()]
                if "/" in target else [p / target for _, p in all_headers.get(target, [])]
            )
            if not sub_matches:
                continue
            sub_matches.sort(key=lambda hp: score_dir(hp.parent))
            chosen = sub_matches[0]
            inc_dir = chosen
            for _ in range(target.count("/") + 1):
                inc_dir = inc_dir.parent
            if inc_dir not in dir_set:
                dir_set.add(inc_dir)
                inc_dirs.append(inc_dir)
            queue.append(chosen)

    return [f"-I{d}" for d in inc_dirs]


def resolve_tu_build(hit, src_root, cc="gcc"):
    """Select the primary TU for `hit` and reconstruct working compiler flags."""
    fdef = hit["target_function"]["file"]
    tus = hit["translation_units"]
    chosen = next((t for t in tus if t["tu"] == fdef), tus[0] if tus else {"tu": fdef, "compilations": []})
    tu_orig = chosen["tu"]
    tu_local = Path(_remap(tu_orig, src_root))

    comp = chosen["compilations"][0] if chosen["compilations"] else {"mode": "unknown", "argv": []}
    rec_flags = _extract_recorded_flags(comp["argv"], src_root, tu_local=tu_local)
    if comp["mode"] == "traced":
        ok, err = _syntax_ok(cc, tu_local, rec_flags)
        if ok:
            return {
                "tu_orig": tu_orig,
                "tu_local": str(tu_local),
                "flags": rec_flags,
                "config_source": "database_traced_compilation",
            }
    else:
        ok, err = _syntax_ok(cc, tu_local, rec_flags)
        if ok and not any("linux-kernel" in f for f in rec_flags):
            return {
                "tu_orig": tu_orig,
                "tu_local": str(tu_local),
                "flags": rec_flags,
                "config_source": f"database_{comp['mode']}_compilation",
            }

    prefix = hit["database"].get("sourceLocationPrefix", "")
    repo_root = Path(_remap(prefix, src_root)) if prefix else tu_local.parent
    if not repo_root.is_dir():
        repo_root = tu_local.parent
    keep_non_inc = [f for f in rec_flags if not f.startswith("-I")]
    inferred = _infer_include_flags(tu_local, repo_root) + keep_non_inc
    ok2, err2 = _syntax_ok(cc, tu_local, inferred)
    if not ok2:
        raise RuntimeError(f"Failed to reconstruct TU compilation for {tu_orig}:\n{err}\n---\n{err2}")
    return {
        "tu_orig": tu_orig,
        "tu_local": str(tu_local),
        "flags": inferred,
        "config_source": f"inferred_repo_includes_from_src_zip (db_mode={comp['mode']})",
    }


def _preprocessed_line_map(tu_local, flags, cc="gcc"):
    """Run `cc -E` once and map `(resolved_file, line_no)` -> preprocessed C lines for X-macro fallback."""
    line_re = re.compile(r'^#\s+(\d+)\s+"([^"]+)"')
    proc = subprocess.run([cc, "-E", *flags, str(tu_local)], capture_output=True, text=True, errors="replace")
    if proc.returncode != 0:
        return {}
    fmap = {}
    cur_file, cur_line = None, 1
    for raw in proc.stdout.splitlines():
        m = line_re.match(raw)
        if m:
            cur_line = int(m.group(1))
            p = m.group(2)
            cur_file = str(Path(p).resolve()) if not p.startswith(("<", "/usr/")) and Path(p).exists() else p
            continue
        if cur_file and not cur_file.startswith(("<", "/usr/")):
            if raw.strip():
                fmap.setdefault((cur_file, cur_line), []).append(raw)
        cur_line += 1
    return fmap


def _compile_check_code(code_str, std_flags, cc="gcc"):
    proc = subprocess.run(
        [cc, "-fsyntax-only", *std_flags, "-x", "c", "-"],
        input=code_str, capture_output=True, text=True,
    )
    return proc.returncode == 0, proc.stderr


def _macro_source(file_bytes, line_no):
    lines = file_bytes.decode("utf-8", errors="replace").splitlines()
    idx = line_no - 1
    if idx < 0 or idx >= len(lines):
        return ""
    out = [lines[idx]]
    while out[-1].rstrip().endswith("\\") and idx + 1 < len(lines):
        idx += 1
        out.append(lines[idx])
    s = "\n".join(out).lstrip()
    return s if s.startswith("#") else "#define " + s


def extract_standalone_poc(tu_local, flags, target_fn, invoked_macros=(), keep_small_static=True):
    """Extract a standalone single-file C PoC and structured components for LLM synthesis."""
    idx = ci.Index.create()
    tu = idx.parse(str(tu_local), args=flags, options=ci.TranslationUnit.PARSE_DETAILED_PROCESSING_RECORD)
    errs = [d for d in tu.diagnostics if d.severity >= ci.Diagnostic.Error]
    if errs:
        raise RuntimeError(f"libclang parse failed on {tu_local}: {errs[:3]}")

    file_cache = {}

    def fbytes(p):
        if p not in file_cache:
            file_cache[p] = Path(p).read_bytes()
        return file_cache[p]

    sys_includes, seen_sys = [], set()
    macros = {}
    raw_decls = []
    order = 0

    for c in tu.cursor.get_children():
        f = c.location.file.name if c.location.file else None
        if not f:
            continue
        is_sys = f.startswith("/usr/")
        order += 1
        if c.kind == ci.CursorKind.INCLUSION_DIRECTIVE and not is_sys:
            inc = c.get_included_file()
            if inc and inc.name.startswith("/usr/"):
                raw = fbytes(f)[c.extent.start.offset:c.extent.end.offset].decode("utf-8", errors="replace").strip()
                if not raw.startswith("#"):
                    raw = "#" + raw
                if raw not in seen_sys:
                    seen_sys.add(raw)
                    sys_includes.append(raw)
        elif c.kind == ci.CursorKind.MACRO_DEFINITION and not is_sys:
            name = c.spelling
            if name and not name.startswith("__"):
                toks = list(c.get_tokens())
                if len(toks) <= 1 and (name.endswith("_H") or name.endswith("_H_") or name.endswith("_INCLUDED")):
                    continue
                macros[name] = (order, f, c.location.line, _macro_source(fbytes(f), c.location.line))
        elif c.kind in DECL_KINDS and not is_sys:
            raw_decls.append((order, f, c))

    units = []
    for ord_i, f, c in raw_decls:
        b = fbytes(f)
        s, e = c.extent.start.offset, c.extent.end.offset
        is_fn_def = c.kind == ci.CursorKind.FUNCTION_DECL and c.is_definition()
        if not is_fn_def:
            depth, k = 0, e
            while k < len(b):
                ch = b[k:k + 1]
                if ch == b"{":
                    depth += 1
                elif ch == b"}":
                    depth = max(0, depth - 1)
                elif ch == b";" and depth == 0:
                    e = k + 1
                    break
                elif ch == b"\n" and depth == 0 and k - e > 80:
                    break
                k += 1
        if units and units[-1]["file"] == f and not (e <= units[-1]["start"] or s >= units[-1]["end"]):
            u = units[-1]
            u["start"] = min(u["start"], s)
            u["end"] = max(u["end"], e)
            u["cursors"].append(c)
        else:
            units.append({"id": len(units), "order": ord_i, "file": f, "start": s, "end": e, "cursors": [c]})

    usr_defs, usr_decls, type_names = {}, {}, {}
    target_unit = None

    for u in units:
        u["text"] = fbytes(u["file"])[u["start"]:u["end"]].decode("utf-8", errors="replace")
        u["start_line"] = fbytes(u["file"])[:u["start"]].count(b"\n") + 1
        u["end_line"] = fbytes(u["file"])[:u["end"]].count(b"\n") + 1
        for c in u["cursors"]:
            if c.kind == ci.CursorKind.FUNCTION_DECL and c.spelling == target_fn and c.is_definition():
                target_unit = u["id"]
            for d in c.walk_preorder():
                if d.kind in (DECL_KINDS | {ci.CursorKind.ENUM_CONSTANT_DECL}):
                    usr = d.get_usr()
                    if usr:
                        usr_decls.setdefault(usr, []).append(u["id"])
                        if d.is_definition() or d.kind in (ci.CursorKind.TYPEDEF_DECL, ci.CursorKind.ENUM_CONSTANT_DECL):
                            usr_defs.setdefault(usr, []).append(u["id"])
                    if d.spelling and d.kind in (ci.CursorKind.TYPEDEF_DECL, ci.CursorKind.ENUM_CONSTANT_DECL):
                        type_names.setdefault(d.spelling, []).append(u["id"])

    if target_unit is None:
        raise RuntimeError(f"Target function `{target_fn}` definition not found in {tu_local}")

    def fn_cursor(u):
        for c in u["cursors"]:
            if c.kind == ci.CursorKind.FUNCTION_DECL:
                return c
        return None

    def should_keep_fn_body(u):
        if u["id"] == target_unit:
            return True
        fns = [c for c in u["cursors"] if c.kind == ci.CursorKind.FUNCTION_DECL and c.is_definition()]
        if not fns:
            return True
        c = fns[0]
        head = u["text"].split("{", 1)[0]
        if "inline" in head:
            return True
        if keep_small_static and c.storage_class == ci.StorageClass.STATIC and u["text"].count("\n") <= 45:
            return True
        return False

    def fn_prototype(u):
        head = u["text"].split("{", 1)[0].rstrip().rstrip(";").strip()
        head = re.sub(r"\bstatic\b\s*", "", head)
        return head + ";"

    def enqueue_usr(usr, queue, kept):
        for v in (usr_defs.get(usr) or usr_decls.get(usr) or ()):
            if v not in kept:
                queue.append(v)

    def enqueue_type(tp, queue, kept, seen_t):
        if not tp or tp.spelling in seen_t:
            return
        seen_t.add(tp.spelling)
        decl = tp.get_declaration()
        if decl and decl.get_usr():
            enqueue_usr(decl.get_usr(), queue, kept)
        if tp.kind == ci.TypeKind.POINTER:
            enqueue_type(tp.get_pointee(), queue, kept, seen_t)
        elif tp.kind in (ci.TypeKind.CONSTANTARRAY, ci.TypeKind.INCOMPLETEARRAY, ci.TypeKind.VARIABLEARRAY):
            enqueue_type(tp.get_array_element_type(), queue, kept, seen_t)
        elif tp.kind == ci.TypeKind.ELABORATED:
            enqueue_type(tp.get_named_type(), queue, kept, seen_t)

    kept_units, kept_macros, seen_types = set(), set(), set()
    for m in invoked_macros:
        if m["name"] in macros:
            kept_macros.add(m["name"])
    queue = [target_unit]

    while queue:
        uid = queue.pop()
        if uid in kept_units:
            continue
        kept_units.add(uid)
        u = units[uid]
        keep_body = should_keep_fn_body(u)
        for c in u["cursors"]:
            for d in c.walk_preorder():
                if not keep_body and d.kind == ci.CursorKind.COMPOUND_STMT:
                    continue
                enqueue_type(d.type, queue, kept_units, seen_types)
                ref = d.referenced
                if ref is not None:
                    enqueue_type(ref.type, queue, kept_units, seen_types)
                    for cand in (ref, ref.canonical):
                        if cand and cand.get_usr():
                            enqueue_usr(cand.get_usr(), queue, kept_units)
        rendered = u["text"] if keep_body else fn_prototype(u)
        tok_queue = list(set(IDENT_RE.findall(rendered))) + list(kept_macros)
        while tok_queue:
            tok = tok_queue.pop()
            if tok in macros and tok not in kept_macros:
                kept_macros.add(tok)
                for sub in IDENT_RE.findall(macros[tok][3]):
                    if sub != tok:
                        tok_queue.append(sub)
                    for v in type_names.get(sub, ()):
                        if v not in kept_units:
                            queue.append(v)
            elif tok in kept_macros:
                for sub in IDENT_RE.findall(macros[tok][3]):
                    if sub in macros and sub not in kept_macros:
                        tok_queue.append(sub)
                    for v in type_names.get(sub, ()):
                        if v not in kept_units:
                            queue.append(v)

    # Identify USRs of functions that are externalized (no kept body in kept_units)
    kept_body_fn_usrs = set()
    for uid in kept_units:
        fc = fn_cursor(units[uid])
        if fc and fc.is_definition() and should_keep_fn_body(units[uid]):
            kept_body_fn_usrs.add(fc.canonical.get_usr())

    extra = set()
    for uid in list(kept_units):
        for c in units[uid]["cursors"]:
            usr = c.get_usr()
            if usr and usr in usr_decls:
                first_decl = min(usr_decls[usr], key=lambda x: units[x]["order"])
                if units[first_decl]["order"] < units[uid]["order"]:
                    extra.add(first_decl)
    kept_units |= extra
    for uid in extra:
        for tok in IDENT_RE.findall(units[uid]["text"]):
            if tok in macros:
                kept_macros.add(tok)

    defines = []
    for flag in flags:
        if flag.startswith("-D"):
            kv = flag[2:].strip()
            k, val = (kv.split("=", 1) if "=" in kv else (kv, "1"))
            defines.append(f"#ifndef {k}\n#define {k} {val}\n#endif")

    ordered_macros = [macros[m][3] for m in sorted(kept_macros, key=lambda n: macros[n][0])]

    preamble_units = []
    external_fns = []
    seen_ext_usrs = set()
    seen_proto_text = set()
    target_block = {}

    for uid in sorted(kept_units, key=lambda i: units[i]["order"]):
        u = units[uid]
        if uid == target_unit:
            is_static = u["cursors"][0].storage_class == ci.StorageClass.STATIC
            target_block = {
                "orig_start_line": u["start_line"],
                "orig_text": u["text"],
                "is_static": is_static,
                "signature": u["text"].split("{", 1)[0].strip(),
            }
            continue

        fc = fn_cursor(u)
        if fc is not None:
            canon_usr = fc.canonical.get_usr()
            fname = fc.spelling
            if canon_usr not in kept_body_fn_usrs and fname != target_fn:
                # Externalized function (prototype only in full_poc, needs stub in exec_poc)
                proto = fn_prototype(u)
                if canon_usr not in seen_ext_usrs:
                    seen_ext_usrs.add(canon_usr)
                    preamble_units.append(proto)
                    if fname not in LIBC_NAMES:
                        params = [
                            {"name": p.spelling or f"arg{idx}", "type": p.type.spelling}
                            for idx, p in enumerate(fc.get_arguments())
                        ]
                        external_fns.append({
                            "name": fname,
                            "return_type": fc.result_type.spelling,
                            "params": params,
                            "prototype": proto,
                        })
                continue
            if not fc.is_definition():
                # Forward prototype for a kept helper or target_fn
                txt = u["text"]
                if txt not in seen_proto_text:
                    seen_proto_text.add(txt)
                    preamble_units.append(txt)
                continue

        preamble_units.append(u["text"])

    out_blocks = []
    if defines:
        out_blocks.append("\n".join(defines))
    if sys_includes:
        out_blocks.append("\n".join(sys_includes))
    if ordered_macros:
        out_blocks.append("\n".join(ordered_macros))
    out_blocks.extend(preamble_units)

    fn_for_obj = (
        "__attribute__((used)) " + target_block["orig_text"]
        if target_block["is_static"] else target_block["orig_text"]
    )
    out_blocks.append(fn_for_obj)

    full_code = "\n\n".join(out_blocks) + "\n"
    preamble_code = "\n\n".join(out_blocks[:-1]) + "\n"

    std_flags = [f for f in flags if f.startswith("-std=")]
    ok_raw, _ = _compile_check_code(full_code, std_flags)
    if not ok_raw:
        # Fallback for X-macros / #undef-redefined header generators (e.g. jemalloc COUNTER_ENUM):
        # substitute non-target preamble units with their exact `cc -E` expanded C declarations.
        fmap = _preprocessed_line_map(tu_local, flags)
        if fmap:
            pp_units = []
            seen_pp_ext = set()
            seen_pp_txt = set()
            external_fns = []
            for uid in sorted(kept_units, key=lambda i: units[i]["order"]):
                if uid == target_unit:
                    continue
                u = units[uid]
                res_f = str(Path(u["file"]).resolve())
                pp_lines = []
                for ln in range(u["start_line"], u["end_line"] + 1):
                    pp_lines.extend(fmap.get((res_f, ln), ()))
                pp_txt = "\n".join(pp_lines).strip()
                fc = fn_cursor(u)
                if fc is not None:
                    canon_usr = fc.canonical.get_usr()
                    fname = fc.spelling
                    if canon_usr not in kept_body_fn_usrs and fname != target_fn:
                        if canon_usr in seen_pp_ext:
                            continue
                        seen_pp_ext.add(canon_usr)
                        head = (pp_txt.split("{", 1)[0] if "{" in pp_txt else (pp_txt or fn_prototype(u)))
                        head = re.sub(r"\bstatic\b\s*", "", head.rstrip().rstrip(";")).strip() + ";"
                        pp_units.append(head)
                        if fname not in LIBC_NAMES:
                            params = [
                                {"name": p.spelling or f"arg{idx}", "type": p.type.spelling}
                                for idx, p in enumerate(fc.get_arguments())
                            ]
                            external_fns.append({
                                "name": fname,
                                "return_type": fc.result_type.spelling,
                                "params": params,
                                "prototype": head,
                            })
                        continue
                    if not fc.is_definition():
                        cand_p = pp_txt or u["text"]
                        if cand_p not in seen_pp_txt:
                            seen_pp_txt.add(cand_p)
                            pp_units.append(cand_p)
                        continue
                if pp_txt and pp_txt not in seen_pp_txt:
                    seen_pp_txt.add(pp_txt)
                    pp_units.append(pp_txt)

            alt_blocks = []
            if defines:
                alt_blocks.append("\n".join(defines))
            if sys_includes:
                alt_blocks.append("\n".join(sys_includes))
            if ordered_macros:
                alt_blocks.append("\n".join(ordered_macros))
            alt_blocks.extend(pp_units)
            alt_blocks.append(fn_for_obj)
            alt_full = "\n\n".join(alt_blocks) + "\n"
            ok_alt, _ = _compile_check_code(alt_full, std_flags)
            if ok_alt:
                full_code = alt_full
                preamble_code = "\n\n".join(alt_blocks[:-1]) + "\n"
                preamble_units = pp_units

    return {
        "code": full_code,
        "preamble_code": preamble_code,
        "line_count": full_code.count("\n"),
        "defines": defines,
        "system_includes": sys_includes,
        "kept_macros": sorted(kept_macros),
        "kept_declarations": len(preamble_units),
        "external_functions": external_fns,
        "target_unit": target_block,
    }
