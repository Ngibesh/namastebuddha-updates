"""Static gate: flag local names that can raise UnboundLocalError.

Detects two real patterns in a function scope:
  1. same-statement self reference: `x = f(x)` (RHS read before the local bind)
  2. read on a line strictly before the first binding in that scope

Loop / with / except / import / comprehension bindings are excluded, and nested
function scopes are never mixed with their parent. Zero-noise by design.
"""
import ast
import sys

NESTED = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef,
          ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)


def scope_nodes(func):
    """Yield nodes belonging to this function scope only."""
    stack = list(func.body)
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, NESTED):
            continue
        stack.extend(ast.iter_child_nodes(node))


def target_names(node):
    return {n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}


def binding_lines(func):
    """name -> set of lines where it is bound in this scope (all binding forms)."""
    lines = {}
    for node in scope_nodes(func):
        names = set()
        if isinstance(node, ast.Assign):
            for t in node.targets:
                names |= target_names(t)
        elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
            names |= target_names(node.target)
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            names |= target_names(node.target)
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            for item in node.items:
                if item.optional_vars is not None:
                    names |= target_names(item.optional_vars)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            names = {node.name}
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                names.add((alias.asname or alias.name).split(".")[0])
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names = {node.name}
        elif isinstance(node, ast.NamedExpr):
            names |= target_names(node.target)
        for name in names:
            lines.setdefault(name, set()).add(node.lineno)
    return lines


def bindings(func):
    """name -> earliest line where it is bound in this scope."""
    return {name: min(lines) for name, lines in binding_lines(func).items()}


def analyze(func, path):
    findings = []
    params = {a.arg for a in func.args.posonlyargs + func.args.args + func.args.kwonlyargs}
    params.update(a.arg for a in (func.args.vararg, func.args.kwarg) if a)
    declared = set()
    for node in scope_nodes(func):
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            declared.update(node.names)
    first = bindings(func)
    bind_lines = binding_lines(func)

    for node in scope_nodes(func):
        if isinstance(node, ast.Assign):
            for t in node.targets:
                for name in target_names(t):
                    if name in params or name in declared:
                        continue
                    if bind_lines.get(name) != {node.lineno}:
                        continue
                    loads = [n for n in ast.walk(node.value) if isinstance(n, ast.Name) and n.id == name]
                    if loads:
                        findings.append((path, func.name, name, node.lineno, "self-referential assignment"))

    reads = [(n.id, n.lineno) for n in scope_nodes(func)
             if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)]
    for name, line in reads:
        if name in params or name in declared:
            continue
        bound = first.get(name)
        if bound is not None and line < bound:
            findings.append((path, func.name, name, line, f"read before first bind on line {bound}"))
    return findings


def scan(path):
    with open(path, encoding="utf-8") as fh:
        tree = ast.parse(fh.read(), path)
    out = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out.extend(analyze(node, path))
    return out


def main(argv):
    total = 0
    for path in argv:
        for f in scan(path):
            total += 1
            print(f"{f[0]}:{f[3]}: '{f[2]}' {f[4]} in {f[1]}()")
    print(f"UNBOUND_LOCAL_HITS {total}")
    return 1 if total else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
