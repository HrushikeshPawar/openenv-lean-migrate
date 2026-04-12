"""Extract function source fragments from C/C++ source files using tree-sitter.

Called at tasks.py load time so every FunctionSpec.source_fragment contains
the real implementation rather than a stub comment.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from tree_sitter import Language, Node, Parser

try:
    import tree_sitter_c as _ts_c

    _C_LANGUAGE: Language | None = Language(_ts_c.language())
except Exception:
    _C_LANGUAGE = None

try:
    import tree_sitter_cpp as _ts_cpp

    _CPP_LANGUAGE: Language | None = Language(_ts_cpp.language())
except Exception:
    _CPP_LANGUAGE = None


def _extract_name_from_declarator(node: Node, code: bytes) -> str | None:
    """Walk a C/C++ declarator node tree to find the bare function name.

    Handles:
      - function_declarator  → declarator (identifier)
      - pointer_declarator   → declarator (recurse)
      - reference_declarator → declarator (recurse)
      - identifier           → the name itself
    """
    if node.type in ("identifier", "field_identifier"):
        return code[node.start_byte : node.end_byte].decode("utf-8")

    if node.type in (
        "function_declarator",
        "pointer_declarator",
        "reference_declarator",
        "abstract_function_declarator",
    ):
        inner = node.child_by_field_name("declarator")
        if inner is not None:
            return _extract_name_from_declarator(inner, code)

    # Fallback: try all named children
    for child in node.named_children:
        result = _extract_name_from_declarator(child, code)
        if result is not None:
            return result

    return None


def _find_function(root: Node, fn_name: str, code: bytes) -> str | None:
    """DFS search for a function_definition whose name matches fn_name.

    Works for both top-level C functions and C++ methods defined inline
    inside a class body.
    """
    if root.type == "function_definition":
        decl = root.child_by_field_name("declarator")
        if decl is not None:
            name = _extract_name_from_declarator(decl, code)
            if name == fn_name:
                return code[root.start_byte : root.end_byte].decode("utf-8")

    for child in root.children:
        result = _find_function(child, fn_name, code)
        if result is not None:
            return result

    return None


def _extract(source_path: Path, fn_name: str, language: Language) -> Optional[str]:
    parser = Parser()
    parser.language = language
    code = source_path.read_bytes()
    tree = parser.parse(code)
    return _find_function(tree.root_node, fn_name, code)


def load_source_fragment(source_path: Path, fn_name: str) -> str:
    """Return the full source text of fn_name from source_path.

    Auto-selects C or C++ parser from the file extension.
    Falls back to a descriptive stub if the function cannot be found
    (e.g. proof-only tasks) rather than raising.
    """
    ext = source_path.suffix.lower()
    if ext in (".c",):
        language = _C_LANGUAGE
    elif ext in (".cpp", ".cc", ".cxx"):
        language = _CPP_LANGUAGE
    else:
        return f"// Source extraction not supported for {ext} files."

    if language is None:
        return f"// tree-sitter parser unavailable for {ext}."

    result = _extract(source_path, fn_name, language)
    if result is None:
        return f"// Function '{fn_name}' not found in {source_path.name}."
    return result


__all__ = ["load_source_fragment"]
