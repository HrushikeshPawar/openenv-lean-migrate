from __future__ import annotations

import ast
import hashlib
import re
from dataclasses import dataclass
from typing import Protocol


def _camel_to_snake(name: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", name).lower()

from tree_sitter import Language, Node, Parser
from tree_sitter_typescript import language_tsx, language_typescript

try:
    from tree_sitter_rust import language as _language_rust_fn
    _RUST_LANGUAGE: Language | None = Language(_language_rust_fn())
except Exception:
    _RUST_LANGUAGE = None

from .tasks import FunctionSpec, Task


@dataclass(frozen=True)
class CodeProvenanceIR:
    parser: str
    parse_ok: bool
    function_name: str
    arity: int | None
    normalized_signature: str | None
    normalized_body_hash: str | None
    source_digest: str
    parse_error: str | None = None


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _strip_js_comments(code: str) -> str:
    result: list[str] = []
    index = 0
    in_string: str | None = None
    escaped = False
    while index < len(code):
        char = code[index]
        next_char = code[index + 1] if index + 1 < len(code) else ""
        if in_string is not None:
            result.append(char)
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == in_string:
                in_string = None
            index += 1
            continue

        if char == "/" and next_char == "/":
            index += 2
            while index < len(code) and code[index] != "\n":
                index += 1
            continue

        if char == "/" and next_char == "*":
            index += 2
            while index + 1 < len(code) and not (
                code[index] == "*" and code[index + 1] == "/"
            ):
                index += 1
            index += 2
            continue

        if char in {'"', "'", "`"}:
            in_string = char
            result.append(char)
            index += 1
            continue

        result.append(char)
        index += 1

    return "".join(result)


def _python_signature(function_node: ast.AST) -> tuple[str, int]:
    assert isinstance(function_node, (ast.FunctionDef, ast.AsyncFunctionDef))
    positional_args = [arg.arg for arg in function_node.args.posonlyargs]
    positional_args.extend(arg.arg for arg in function_node.args.args)
    keyword_only_args = [arg.arg for arg in function_node.args.kwonlyargs]
    arity = len(positional_args) + len(keyword_only_args)
    params = positional_args[:]
    if function_node.args.vararg is not None:
        params.append(f"*{function_node.args.vararg.arg}")
    elif keyword_only_args:
        params.append("*")
    params.extend(keyword_only_args)
    if function_node.args.kwarg is not None:
        params.append(f"**{function_node.args.kwarg.arg}")
    return f"def {function_node.name}({', '.join(params)})", arity


def _node_text(code_bytes: bytes, node: Node) -> str:
    return code_bytes[node.start_byte : node.end_byte].decode("utf-8")


class SubmissionParser(Protocol):
    parser_name: str

    def parse(self, function_name: str, submission_code: str) -> CodeProvenanceIR:
        ...


class PythonAstSubmissionParser:
    parser_name = "python.ast"

    def parse(self, function_name: str, submission_code: str) -> CodeProvenanceIR:
        try:
            module = ast.parse(submission_code)
        except SyntaxError as error:
            return CodeProvenanceIR(
                parser=self.parser_name,
                parse_ok=False,
                function_name=function_name,
                arity=None,
                normalized_signature=None,
                normalized_body_hash=None,
                source_digest=_sha256_text(submission_code.strip()),
                parse_error=str(error),
            )

        function_node = next(
            (
                node
                for node in module.body
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name == function_name
            ),
            None,
        )
        if function_node is None:
            return CodeProvenanceIR(
                parser=self.parser_name,
                parse_ok=False,
                function_name=function_name,
                arity=None,
                normalized_signature=None,
                normalized_body_hash=None,
                source_digest=_sha256_text(submission_code.strip()),
                parse_error=f"Function '{function_name}' was not found in the submission.",
            )

        normalized_signature, arity = _python_signature(function_node)
        normalized_body = ast.dump(function_node, include_attributes=False)
        return CodeProvenanceIR(
            parser=self.parser_name,
            parse_ok=True,
            function_name=function_name,
            arity=arity,
            normalized_signature=normalized_signature,
            normalized_body_hash=_sha256_text(normalized_body),
            source_digest=_sha256_text(submission_code.strip()),
        )


class TreeSitterFunctionParser:
    def __init__(
        self,
        parser_name: str,
        language: Language,
        function_node_types: tuple[str, ...] = ("function_declaration",),
        name_field: str = "name",
        parameters_field: str = "parameters",
        body_field: str = "body",
    ) -> None:
        self.parser_name = parser_name
        self._parser = Parser()
        self._parser.language = language
        self._function_node_types = function_node_types
        self._name_field = name_field
        self._parameters_field = parameters_field
        self._body_field = body_field

    def _find_function_node(
        self, root: Node, code_bytes: bytes, function_name: str
    ) -> Node | None:
        stack = [root]
        while stack:
            node = stack.pop()
            if node.type in self._function_node_types:
                name_node = node.child_by_field_name(self._name_field)
                if name_node is not None and _node_text(code_bytes, name_node) == function_name:
                    return node
            stack.extend(reversed(node.named_children))
        return None

    def parse(self, function_name: str, submission_code: str) -> CodeProvenanceIR:
        code_bytes = submission_code.encode("utf-8")
        tree = self._parser.parse(code_bytes)
        root = tree.root_node
        if root.has_error:
            return CodeProvenanceIR(
                parser=self.parser_name,
                parse_ok=False,
                function_name=function_name,
                arity=None,
                normalized_signature=None,
                normalized_body_hash=None,
                source_digest=_sha256_text(submission_code.strip()),
                parse_error="Tree-sitter reported syntax errors in the submission.",
            )

        function_node = self._find_function_node(root, code_bytes, function_name)
        if function_node is None:
            return CodeProvenanceIR(
                parser=self.parser_name,
                parse_ok=False,
                function_name=function_name,
                arity=None,
                normalized_signature=None,
                normalized_body_hash=None,
                source_digest=_sha256_text(submission_code.strip()),
                parse_error=f"Function '{function_name}' was not found in the submission.",
            )

        name_node = function_node.child_by_field_name(self._name_field)
        params_node = function_node.child_by_field_name(self._parameters_field)
        body_node = function_node.child_by_field_name(self._body_field)
        if name_node is None or params_node is None or body_node is None:
            return CodeProvenanceIR(
                parser=self.parser_name,
                parse_ok=False,
                function_name=function_name,
                arity=None,
                normalized_signature=None,
                normalized_body_hash=None,
                source_digest=_sha256_text(submission_code.strip()),
                parse_error=f"Function '{function_name}' is missing a name, parameters, or body.",
            )

        arity = len(params_node.named_children)
        normalized_signature = f"function {_node_text(code_bytes, name_node)}{_node_text(code_bytes, params_node)}"
        normalized_body = re.sub(
            r"\s+",
            " ",
            _strip_js_comments(_node_text(code_bytes, body_node)),
        ).strip()
        return CodeProvenanceIR(
            parser=self.parser_name,
            parse_ok=True,
            function_name=function_name,
            arity=arity,
            normalized_signature=normalized_signature,
            normalized_body_hash=_sha256_text(normalized_body),
            source_digest=_sha256_text(submission_code.strip()),
        )


_PYTHON_PARSER = PythonAstSubmissionParser()
_TS_PARSER = TreeSitterFunctionParser(
    parser_name="tree-sitter.typescript",
    language=Language(language_typescript()),
)
_TSX_PARSER = TreeSitterFunctionParser(
    parser_name="tree-sitter.tsx",
    language=Language(language_tsx()),
)

_PARSERS: dict[str, SubmissionParser] = {
    "python": _PYTHON_PARSER,
    "typescript": _TS_PARSER,
    "tsx": _TSX_PARSER,
}

if _RUST_LANGUAGE is not None:
    _PARSERS["rust"] = TreeSitterFunctionParser(
        parser_name="tree-sitter.rust",
        language=_RUST_LANGUAGE,
        function_node_types=("function_item",),
        name_field="name",
        parameters_field="parameters",
        body_field="body",
    )


def build_submission_provenance(
    task: Task, function_spec: FunctionSpec, submission_code: str
) -> CodeProvenanceIR:
    parser = _PARSERS.get(task.target_language)
    if parser is None:
        return CodeProvenanceIR(
            parser=task.target_language,
            parse_ok=False,
            function_name=function_spec.name,
            arity=None,
            normalized_signature=None,
            normalized_body_hash=None,
            source_digest=_sha256_text(submission_code.strip()),
            parse_error=f"Unsupported target language '{task.target_language}'.",
        )

    if task.target_language == "rust":
        candidate_names = []
        snake_name = _camel_to_snake(function_spec.name)
        if snake_name not in candidate_names:
            candidate_names.append(snake_name)
        if function_spec.name not in candidate_names:
            candidate_names.append(function_spec.name)

        last_result: CodeProvenanceIR | None = None
        for fn_name in candidate_names:
            provenance = parser.parse(fn_name, submission_code)
            last_result = provenance
            if provenance.parse_ok:
                return provenance
        assert last_result is not None
        return last_result

    return parser.parse(function_spec.name, submission_code)


__all__ = [
    "CodeProvenanceIR",
    "SubmissionParser",
    "build_submission_provenance",
]
