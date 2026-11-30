"""Check a submitted bug location against the code the agent actually read."""

import ast


def find_symbol(source: str, name: str) -> tuple[int, int] | None:
    """Line range of a function/class (anywhere) or a module-level variable called `name`."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return None
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == name:
            return node.lineno, node.end_lineno or node.lineno
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(t, ast.Name) and t.id == name for t in targets):
                return node.lineno, node.end_lineno or node.lineno
    return None


def verify_location(
    file: str, symbol: str, start_line: int, end_line: int, files_read: dict[str, str]
) -> list[str]:
    """Return a list of problems (empty list = verified)."""
    path = file.strip().lstrip("/")
    if path not in files_read:
        return [f"{path} was not read in this run; read it before submitting."]

    source = files_read[path]
    total = len(source.splitlines())
    problems: list[str] = []

    if start_line > end_line:
        problems.append("start_line is after end_line.")
    if end_line > total:
        problems.append(f"{path} has only {total} lines; end_line {end_line} is outside the file.")

    span = find_symbol(source, symbol)
    if span is None:
        problems.append(f"No function, class or module-level variable named {symbol!r} in {path}.")
    elif start_line > span[1] or end_line < span[0]:
        problems.append(
            f"Lines {start_line}-{end_line} are outside {symbol} "
            f"(lines {span[0]}-{span[1]})."
        )
    return problems