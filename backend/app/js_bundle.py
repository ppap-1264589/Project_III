"""Gộp ES modules của thư mục frontend trong bộ nhớ (không cần Node hay bước build tay).

Mỗi trang chỉ tải một file `/bundles/<entry>.js` duy nhất. Cache tự động cập nhật
mỗi khi file nguồn `.js` thay đổi kích thước hoặc thời gian sửa đổi (`mtime_ns`).
"""
from __future__ import annotations

import hashlib
import json
import posixpath
import re
from dataclasses import dataclass
from pathlib import Path
from threading import Lock

from fastapi import HTTPException, Request, Response

ALLOWED_ENTRIES = frozenset({"app.js", "admin.js", "timetable.js"})

_IMPORT_NAMED_RE = re.compile(
    r"[ \t]*import\s*\{([^}]*)\}\s*from\s*([\"'])([^\"']+)\2\s*;?[ \t]*(?:\r?\n|$)",
)
_IMPORT_SIDE_EFFECT_RE = re.compile(
    r"[ \t]*import\s*([\"'])([^\"']+)\1\s*;?[ \t]*(?:\r?\n|$)",
)
_EXPORT_FN_CLASS_RE = re.compile(
    r"([ \t]*)export\s+((?:async\s+)?function|class)\s+([A-Za-z_$][\w$]*)",
)
_EXPORT_VAR_RE = re.compile(
    r"([ \t]*)export\s+(const|let|var)\s+",
)
_EXPORT_LIST_RE = re.compile(
    r"[ \t]*export\s*\{([^}]*)\}\s*;?[ \t]*(?:\r?\n|$)",
)

_REGEX_PREV_CHARS = frozenset("(,=:![!&|?{};~^+-*%<>")
_REGEX_PREV_WORDS = frozenset({
    "return", "typeof", "void", "delete", "in", "instanceof", "new", "case", "throw", "else", "of",
})


@dataclass
class _BundleCacheEntry:
    signature: tuple[tuple[str, int, int], ...]
    content: bytes
    etag: str


_bundle_cache: dict[tuple[Path, str], _BundleCacheEntry] = {}
_bundle_cache_lock = Lock()


def _resolve_module_id(current_id: str, specifier: str) -> str:
    if not specifier.startswith("."):
        raise ValueError(f"Chỉ hỗ trợ import tương đối trong {current_id}: {specifier}")
    clean = specifier.split("?", 1)[0]
    joined = posixpath.normpath(posixpath.join(posixpath.dirname(current_id), clean))
    if joined.startswith("..") or joined.startswith("/"):
        raise ValueError(f"Đường dẫn import vượt ra ngoài frontend trong {current_id}: {specifier}")
    return joined


def _can_start_regex(source: str, pos: int) -> bool:
    j = pos - 1
    while j >= 0 and source[j] in " \t\r\n":
        j -= 1
    if j < 0:
        return True
    ch = source[j]
    if ch in _REGEX_PREV_CHARS:
        return True
    if ch.isalnum() or ch in "_$":
        start = j
        while start > 0 and (source[start - 1].isalnum() or source[start - 1] in "_$"):
            start -= 1
        return source[start : j + 1] in _REGEX_PREV_WORDS
    return False


def _skip_js_literal_or_comment(source: str, i: int) -> int:
    """Nếu tại `i` là chuỗi, template literal, comment hoặc regex thì trả vị trí ngay sau nó."""
    n = len(source)
    ch = source[i]
    if ch in ("'", '"'):
        i += 1
        while i < n:
            if source[i] == "\\":
                i += 2
            elif source[i] == ch:
                return i + 1
            else:
                i += 1
        return n
    if ch == "`":
        i += 1
        while i < n:
            if source[i] == "\\":
                i += 2
            elif source[i] == "`":
                return i + 1
            elif source[i] == "$" and i + 1 < n and source[i + 1] == "{":
                i += 2
                depth = 1
                while i < n and depth > 0:
                    nxt = _skip_js_literal_or_comment(source, i)
                    if nxt != i:
                        i = nxt
                        continue
                    if source[i] == "{":
                        depth += 1
                    elif source[i] == "}":
                        depth -= 1
                    i += 1
            else:
                i += 1
        return n
    if ch == "/" and i + 1 < n:
        nxt = source[i + 1]
        if nxt == "/":
            nl = source.find("\n", i + 2)
            return n if nl < 0 else nl + 1
        if nxt == "*":
            end = source.find("*/", i + 2)
            return n if end < 0 else end + 2
        if _can_start_regex(source, i):
            i += 1
            in_class = False
            while i < n:
                if source[i] == "\\":
                    i += 2
                elif source[i] == "[":
                    in_class = True
                    i += 1
                elif source[i] == "]":
                    in_class = False
                    i += 1
                elif source[i] == "/" and not in_class:
                    i += 1
                    while i < n and source[i].isalpha():
                        i += 1
                    return i
                else:
                    i += 1
            return n
    return i


def _extract_var_export_names(source: str, start: int) -> list[str]:
    """Đọc danh sách tên biến của câu lệnh `export const/let/var a = ..., b = ...;`."""
    names: list[str] = []
    n = len(source)
    i = start
    depth = 0
    expect_name = True

    while i < n:
        nxt = _skip_js_literal_or_comment(source, i)
        if nxt != i:
            i = nxt
            continue
        ch = source[i]
        if ch in " \t\r\n":
            i += 1
            continue
        if expect_name and depth == 0:
            match = re.match(r"[A-Za-z_$][\w$]*", source[i:])
            if match:
                names.append(match.group(0))
                i += match.end()
                expect_name = False
                continue
        if ch in "([{":
            depth += 1
        elif ch in ")]}":
            depth = max(0, depth - 1)
        elif depth == 0 and ch == ",":
            expect_name = True
        elif depth == 0 and ch == ";":
            break
        i += 1
    return names


def _transform_module(module_id: str, source: str) -> tuple[str, list[str]]:
    """Chuyển một file ES module thành thân hàm bọc và trả về danh sách module phụ thuộc."""
    dependencies: list[str] = []
    exported: list[tuple[str, str]] = []  # (tên export, tên biến cục bộ)

    def add_dep(specifier: str) -> str:
        dep_id = _resolve_module_id(module_id, specifier)
        if dep_id not in dependencies:
            dependencies.append(dep_id)
        return dep_id

    def replace_named_import(match: re.Match) -> str:
        dep_id = add_dep(match.group(3))
        items = []
        for raw in match.group(1).split(","):
            spec = raw.strip()
            if not spec:
                continue
            if " as " in spec:
                orig, alias = (part.strip() for part in spec.split(" as ", 1))
                items.append(f"{orig}: {alias}")
            else:
                items.append(spec)
        return f"const {{ {', '.join(items)} }} = __load({json.dumps(dep_id)});\n"

    def replace_side_effect_import(match: re.Match) -> str:
        dep_id = add_dep(match.group(2))
        return f"__load({json.dumps(dep_id)});\n"

    def replace_fn_or_class(match: re.Match) -> str:
        indent, kind, name = match.groups()
        exported.append((name, name))
        return f"{indent}{kind} {name}"

    def replace_var_export(match: re.Match) -> str:
        indent, kind = match.groups()
        for name in _extract_var_export_names(match.string, match.end()):
            exported.append((name, name))
        return f"{indent}{kind} "

    def replace_export_list(match: re.Match) -> str:
        for raw in match.group(1).split(","):
            spec = raw.strip()
            if not spec:
                continue
            if " as " in spec:
                local, alias = (part.strip() for part in spec.split(" as ", 1))
                exported.append((alias, local))
            else:
                exported.append((spec, spec))
        return ""

    out: list[str] = []
    n = len(source)
    i = 0
    at_line_start = True
    brace_depth = 0

    while i < n:
        if at_line_start and brace_depth == 0:
            if m := _IMPORT_NAMED_RE.match(source, i):
                out.append(replace_named_import(m))
                i = m.end()
                at_line_start = True
                continue
            if m := _IMPORT_SIDE_EFFECT_RE.match(source, i):
                out.append(replace_side_effect_import(m))
                i = m.end()
                at_line_start = True
                continue
            if m := _EXPORT_FN_CLASS_RE.match(source, i):
                out.append(replace_fn_or_class(m))
                i = m.end()
                at_line_start = False
                continue
            if m := _EXPORT_VAR_RE.match(source, i):
                out.append(replace_var_export(m))
                i = m.end()
                at_line_start = False
                continue
            if m := _EXPORT_LIST_RE.match(source, i):
                out.append(replace_export_list(m))
                i = m.end()
                at_line_start = True
                continue

        nxt = _skip_js_literal_or_comment(source, i)
        if nxt != i:
            chunk = source[i:nxt]
            out.append(chunk)
            if chunk.endswith("\n"):
                at_line_start = True
            elif "\n" in chunk:
                at_line_start = chunk.rsplit("\n", 1)[1].strip() == ""
            else:
                at_line_start = False
            i = nxt
            continue

        ch = source[i]
        out.append(ch)
        if ch == "{":
            brace_depth += 1
            at_line_start = False
        elif ch == "}":
            brace_depth = max(0, brace_depth - 1)
            at_line_start = False
        elif ch == "\n":
            at_line_start = True
        elif ch not in " \t\r":
            at_line_start = False
        i += 1

    transformed = "".join(out)

    if exported:
        seen = set()
        entries = []
        for export_name, local_name in exported:
            if export_name in seen:
                continue
            seen.add(export_name)
            entries.append(export_name if export_name == local_name else f"{export_name}: {local_name}")
        transformed += f"\nreturn {{ {', '.join(entries)} }};\n"
    else:
        transformed += "\nreturn {};\n"

    return transformed, dependencies


def _collect_bundle(static_dir: Path, entry: str) -> tuple[bytes, tuple[tuple[str, int, int], ...]]:
    root = static_dir.resolve()
    modules: dict[str, str] = {}
    signature_items: list[tuple[str, int, int]] = []

    def visit(module_id: str) -> None:
        if module_id in modules:
            return
        file_path = (root / module_id).resolve()
        if root not in file_path.parents or not file_path.is_file():
            raise FileNotFoundError(f"Không tìm thấy module: {module_id}")
        stat = file_path.stat()
        signature_items.append((module_id, stat.st_mtime_ns, stat.st_size))
        source = file_path.read_text(encoding="utf-8")
        body, deps = _transform_module(module_id, source)
        modules[module_id] = body
        for dep in deps:
            visit(dep)

    visit(entry)
    definitions = [
        f'// --- {module_id} ---\n{json.dumps(module_id)}: function (__load) {{\n"use strict";\n{body}\n}}'
        for module_id, body in modules.items()
    ]
    bundle_text = (
        f"// Auto-bundled in memory by FastAPI from {entry}.\n"
        "(() => {\n"
        "const __modules = {\n"
        + ",\n".join(definitions)
        + "\n};\n"
        "const __cache = new Map();\n"
        "const __loading = new Set();\n"
        "function __load(id) {\n"
        "  if (__cache.has(id)) return __cache.get(id);\n"
        '  if (__loading.has(id)) throw new Error("Circular module dependency: " + id);\n'
        "  __loading.add(id);\n"
        "  try {\n"
        "    const exports = __modules[id](__load);\n"
        "    __cache.set(id, exports);\n"
        "    return exports;\n"
        "  } finally {\n"
        "    __loading.delete(id);\n"
        "  }\n"
        "}\n"
        f"__load({json.dumps(entry)});\n"
        "})();\n"
        f"//# sourceURL=/bundles/{entry}\n"
    )
    return bundle_text.encode("utf-8"), tuple(signature_items)


def _signature_matches(static_dir: Path, signature: tuple[tuple[str, int, int], ...]) -> bool:
    for module_id, mtime_ns, size in signature:
        file_path = static_dir / module_id
        try:
            stat = file_path.stat()
        except OSError:
            return False
        if stat.st_mtime_ns != mtime_ns or stat.st_size != size:
            return False
    return True


def build_bundle(static_dir: Path, entry: str) -> tuple[bytes, str]:
    """Trả về `(bytes_js, etag)` cho một entry trong `ALLOWED_ENTRIES`, có cache theo mtime."""
    if entry not in ALLOWED_ENTRIES:
        raise HTTPException(404, "Không tìm thấy gói JavaScript yêu cầu.")
    key = (static_dir.resolve(), entry)
    with _bundle_cache_lock:
        cached = _bundle_cache.get(key)
        if cached is not None and _signature_matches(static_dir, cached.signature):
            return cached.content, cached.etag

        content, signature = _collect_bundle(static_dir, entry)
        etag = f'"{hashlib.sha256(content).hexdigest()[:16]}"'
        _bundle_cache[key] = _BundleCacheEntry(signature=signature, content=content, etag=etag)
        return content, etag


def _etag_matches(header_value: str | None, etag: str) -> bool:
    if not header_value:
        return False
    target = etag.removeprefix("W/").strip()
    for part in header_value.split(","):
        token = part.strip()
        if token == "*" or token.removeprefix("W/").strip() == target:
            return True
    return False


def serve_bundle(static_dir: Path, entry: str, request: Request) -> Response:
    content, etag = build_bundle(static_dir, entry)
    headers = {"Cache-Control": "no-cache", "ETag": etag}
    if _etag_matches(request.headers.get("if-none-match"), etag):
        return Response(status_code=304, headers=headers)
    return Response(content=content, media_type="application/javascript; charset=utf-8", headers=headers)
