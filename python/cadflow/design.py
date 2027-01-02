"""Portable snapshots of the operations that contributed to one exported result."""

from __future__ import annotations

import ast
import builtins
import linecache
import math
import operator
import sys
from collections import Counter, defaultdict
from contextlib import nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, field
from fractions import Fraction
from functools import lru_cache, partial, wraps
from hashlib import blake2s
from inspect import CO_VARARGS, CO_VARKEYWORDS, getattr_static, signature
from itertools import islice
from math import isclose, isfinite
from numbers import Real
from operator import index as integer_index
from pathlib import Path
from sys import float_info
from types import BuiltinFunctionType, FunctionType, MethodType, ModuleType
from typing import Any


CAPTURE_ANALYSIS_REVISION = 4

_MATH_MEMBERS = {
    name: value for name, value in vars(math).items()
    if name in ("pi", "tau", "e") or (
        type(value) is BuiltinFunctionType and value.__self__ is math and value.__name__ == name)
}


# Script inputs exist only for the duration of one producer run. Never retain
# Python frames or add tracing fields to the replayable coordinate-system data.
_capture_inputs = ContextVar("cadflow_design_inputs", default=((), None))
_model_references = ContextVar("cadflow_model_references", default=None)
_POLE_SURFACES = {"bezier_surface", "make_bezier_surface_rface", "make_bspline_surface_rface"}
_LINEAR_PATTERN = "linear_pattern_rsolidlist"
_RADIAL_PATTERN = "radial_pattern_rsolidlist"
_PATTERNS = (_LINEAR_PATTERN, _RADIAL_PATTERN)


@dataclass
class _SourceFlow:
    controls: list
    functions: dict
    methods: dict
    classes: dict
    writes: dict
    imports: dict
    names: dict
    loop_bounds: dict
    escapes: dict
    results: dict = field(default_factory=lambda: defaultdict(list))
    consumers: dict = field(default_factory=lambda: defaultdict(set))
    call_arguments: dict = field(default_factory=lambda: defaultdict(set))
    cell_writes: dict = field(default_factory=lambda: defaultdict(list))
    cell_inputs: dict = field(default_factory=dict)
    field_writes: dict = field(default_factory=lambda: defaultdict(list))
    cell_helpers: dict = field(default_factory=dict)
    shared_values: set = field(default_factory=set)
    row_reads: dict = field(default_factory=dict)
    loop_coefficients: dict = field(default_factory=dict)
    unpacked_reads: dict = field(default_factory=dict)
    edge_queries: dict = field(default_factory=dict)
    namespace_inputs: set = field(default_factory=set)
    math_members: dict = field(default_factory=dict)
    validations: dict = field(default_factory=dict)
    call_guards: dict = field(default_factory=dict)
    function_parents: dict = field(default_factory=dict)
    statements: list = field(default_factory=list)


def _argument_map(definition, call, bound):
    """Map supplied arguments to their formal names, without evaluating defaults."""
    if any(isinstance(a, ast.Starred) for a in call.args) or any(k.arg is None for k in call.keywords):
        return None
    args = definition.args
    positional = [*args.posonlyargs, *args.args]
    if bound:
        positional = positional[1:]
    if len(call.args) > len(positional) or args.vararg or args.kwarg:
        return None
    values = {p.arg: a for p, a in zip(positional, call.args)}
    values.update((k.arg, k.value) for k in call.keywords)
    return values


def _math_members(tree, parents, flow, reads, assignments):
    """Recognize ordinary math references only, never coefficients or evaluated results."""
    imports = {}
    for node in parents:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for item in node.names:
                name = item.asname or item.name.split(".")[0]
                if name == "*":
                    return {}
                if (item.name if isinstance(node, ast.Import) else node.module) == "math":
                    if parents[node] is not tree or name in imports or getattr(node, "level", 0):
                        return {}
                    imports[name] = item.name if isinstance(node, ast.ImportFrom) else None
    if flow.namespace_inputs or any(name in flow.functions or name in flow.classes
                                    or assignments.get(("<module>", name)) for name in imports):
        return {}
    members = {}
    for node, parent in parents.items():
        if isinstance(node, ast.alias) and (node.asname or node.name.split(".")[0]) in imports:
            if (node.name if isinstance(parent, ast.Import) else parent.module) != "math":
                return {}
        if isinstance(node, ast.Attribute) and node.attr in (
                "modules", "__dict__", "__globals__", "globals", "__import__", "import_module"):
            return {}
        if isinstance(node, ast.ImportFrom) and node.module in ("sys", "importlib", "builtins") and any(
                item.name in ("modules", "import_module", "globals", "__import__") for item in node.names):
            return {}
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.startswith("math."):
            return {}
        if not isinstance(node, ast.Name):
            continue
        if node.id in ("exec", "eval", "__import__", "locals", "vars"):
            return {}
        if node.id == "globals":
            # Allow read-only parameter lookups over a fixed set of source names.
            lookup = parents.get(parent)
            if not (isinstance(parent, ast.Call) and isinstance(lookup, ast.Subscript)
                    and lookup.value is parent and isinstance(lookup.ctx, ast.Load)):
                return {}
            key = lookup.slice
            if isinstance(key, ast.Constant) and key.value not in imports:
                continue
            binding = flow.names.get(key)
            target = binding[0] if binding else None
            gen = parents.get(target)
            if not isinstance(gen, ast.comprehension) or not isinstance(gen.iter, ast.Name):
                return {}
            writes = flow.writes.get(flow.names.get(gen.iter), ())
            if len(writes) != 1 or not isinstance(writes[0], (ast.Set, ast.Tuple, ast.List)) or not all(
                    isinstance(v, ast.Constant) and v.value not in imports for v in writes[0].elts):
                return {}
        if node.id not in imports:
            continue
        if node not in reads:
            return {}
        member, reference = imports[node.id], node
        if member is None:
            if not isinstance(parent, ast.Attribute) or not isinstance(parent.ctx, ast.Load):
                return {}
            member, reference = parent.attr, parent
            parent = parents[parent]
        if member not in _MATH_MEMBERS:
            return {}
        if type(_MATH_MEMBERS[member]) is BuiltinFunctionType and not (
                isinstance(parent, ast.Call) and parent.func is reference):
            return {}
        members[node] = member
    return members


@lru_cache(maxsize=8)
def _source_calls(source):
    tree = ast.parse(source)
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    calls, assignments, globals_by_scope, returns = {}, {}, {}, {}
    locals_by_scope, nonlocals, aliases, mutable = {}, {}, [], set()
    containers, mutations, stored = defaultdict(set), [], []
    implicit_writes = []
    nested, formals, passed = set(), set(), set()
    saved_mutations = {}
    controls, math_imports = [], set()
    visible_targets, fixed_indices, shadowed = {}, set(), set()
    comprehension_targets = {v for gen in parents if isinstance(gen, ast.comprehension)
                             for v in ast.walk(gen.target) if isinstance(v, ast.Name) and isinstance(v.ctx, ast.Store)}
    flow = _SourceFlow(controls, defaultdict(list), {}, {}, defaultdict(list), {}, {}, {}, defaultdict(set))
    flow.statements = tree.body

    def scope_of(node):
        while node in parents and not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            # Defaults execute in the defining scope. The ast.arg declarations
            # themselves still belong to the function being defined.
            if isinstance(node, ast.expr) and isinstance(parents[node], ast.arguments):
                node = parents[parents[node]]
            node = parents[node]
        return node

    def propagates_errors(expr):
        # An unknown manager may swallow a failed operation. CadFlow's public
        # construction contexts always propagate the exception.
        if not isinstance(expr, ast.Call):
            return False
        contexts = {"GraphSession", "Model", "Workplane"}
        func = expr.func
        base = func.value if isinstance(func, ast.Attribute) else func
        if (not isinstance(base, ast.Name) or base.id in flow.functions or base.id in flow.classes
                or owner(scope_of(base), base.id) != ("<module>", base.id) or base.id in locals_by_scope.get(tree, ())):
            return False
        module, member = flow.imports.get(base.id, (None, None))
        if isinstance(func, ast.Name):
            if (module, member) == ("contextlib", "nullcontext"):
                # Only a direct, unshadowed stdlib import. A manager with the
                # same spelling may suppress exceptions and change the result.
                bindings = [parents[a] for a in parents if isinstance(a, ast.alias)
                            and (a.asname or a.name.split(".")[0]) in (base.id, "*")]
                return (len(bindings) == 1 and parents[bindings[0]] is tree and not bindings[0].level
                        and bindings[0].lineno < expr.lineno and not flow.namespace_inputs
                        and not any(isinstance(n, ast.Name) and n.id == base.id
                                    and (not isinstance(n.ctx, ast.Load) or not isinstance(p, ast.Call)
                                         or p.func is not n or not isinstance(parents.get(p), ast.withitem))
                                    for n, p in parents.items()))
            return module == "cadflow" and member in contexts
        # Notebook cells may receive the module from a preceding cell.
        return module in (None, "cadflow") and member is None and func.attr in contexts

    def measurement(expr):
        # Printing or reducing values does not make nested user calls safe:
        # a later argument may mutate the body only if an earlier one succeeds.
        for item in ast.walk(expr):
            if isinstance(item, (ast.NamedExpr, ast.Yield, ast.YieldFrom, ast.Await)):
                return False
            if isinstance(item, ast.Call):
                fn = item.func
                if (isinstance(fn, ast.Name) and fn.id not in shadowed and "*" not in shadowed
                        and fn.id in ("abs", "round", "len", "sum", "all", "any")):
                    continue
                if not (isinstance(fn, ast.Attribute) and fn.attr in ("get_faces", "get_volume", "get_area", "get_center")
                        and not item.args and not item.keywords):
                    return False
        return True

    def diagnostic(statement):
        if isinstance(statement, ast.Pass):
            return True
        if not isinstance(statement, ast.Expr) or not isinstance(statement.value, ast.Call):
            return False
        fn = statement.value.func
        return (isinstance(fn, ast.Name) and fn.id == "print" and fn.id not in shadowed and "*" not in shadowed
                and not statement.value.keywords and all(map(measurement, statement.value.args)))

    def guard_scope(node):
        # None denotes a protected statement. Otherwise a validation matters
        # only if the enclosing function is itself called under a handler.
        scope = scope_of(node)
        while node is not scope:
            parent = parents[node]
            if isinstance(parent, (ast.Try, getattr(ast, "TryStar", ast.Try))) and parent.handlers and node in parent.body:
                if (parent.orelse or not all(map(diagnostic, parent.body))
                        or not all(diagnostic(s) for h in parent.handlers for s in h.body)):
                    return None
            if (isinstance(parent, (ast.With, ast.AsyncWith)) and node in parent.body
                    and not all(propagates_errors(item.context_expr) for item in parent.items)):
                return None
            node = parent
        return scope

    def owner(scope, name):
        while scope is not tree and name not in globals_by_scope.get(scope, ()):
            if name in locals_by_scope.get(scope, ()) and name not in nonlocals.get(scope, ()):
                return getattr(scope, "name", "<lambda>"), name
            scope = scope_of(parents[scope])
        return "<module>", name

    def lexical_key(target):
        scope = scope_of(target)
        if target in comprehension_targets:
            return target, target.id
        if isinstance(target.ctx, ast.Load) and target.id in index_names:
            child = target
            while child is not tree:
                binding = visible_targets.get(child, {}).get(target.id)
                if binding is not None:
                    return binding, target.id
                parent = parents[child]
                if isinstance(parent, ast.Lambda):
                    if child is parent.body and target.id in locals_by_scope.get(parent, ()):
                        return "<lambda>", target.id
                    scope = scope_of(parents[parent])
                elif parent is scope:
                    break
                child = parent
        return owner(scope, target.id)

    def control_key(scope, target):
        key = lexical_key(target)
        if scope not in flow.methods or key[0] != scope.name:
            return key
        # Instance state is shared across methods of this class. Ordinary
        # locals (including constructor arguments) belong to one definition.
        args = [*scope.args.posonlyargs, *scope.args.args]
        parent = parents[target]
        if args and target.id == args[0].arg and isinstance(parent, ast.Attribute):
            return flow.methods[scope], parent.attr
        return scope, target.id

    collection = (ast.List, ast.Dict, ast.Set, ast.ListComp, ast.DictComp, ast.SetComp)

    def mutable_result(value):
        if isinstance(value, ast.IfExp):
            return mutable_result(value.body) or mutable_result(value.orelse)
        # A slice can be a fresh list. An opaque caller can reorder that
        # copy without modifying the initializer's source.
        return (isinstance(value, collection)
                or (isinstance(value, ast.Subscript) and isinstance(value.slice, ast.Slice))
                or (isinstance(value, ast.Call) and getattr(value.func, "attr", getattr(value.func, "id", None))
                    == "linear_pattern_rsolidlist")
                or (isinstance(value, ast.Tuple) and any(isinstance(v, (ast.List, ast.ListComp)) for v in ast.walk(value)))
                or (isinstance(value, ast.Call) and isinstance(value.func, ast.Name)
                    and value.func.id in ("dict", "list", "set", "tuple")))

    def outer_write(key, scope):
        return not isinstance(key[0], ast.Name) and key[0] != getattr(scope, "name", "<module>")

    def outer_value(scope, value):
        # A local from another activation cannot be resolved in the reader's frame.
        if value is not None and any(
                isinstance(v, ast.Name) and v.id in locals_by_scope.get(scope, ()) for v in ast.walk(value)):
            return None
        return value

    def cell_write(scope, name, value):
        if isinstance(scope, ast.FunctionDef) and any(
                isinstance(d, ast.Attribute) and d.attr == "cell" for d in scope.decorator_list):
            flow.cell_writes[name].append(value)

    def write(node, target, value, simple=False):
        scope = scope_of(node)
        if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name):
            flow.field_writes[lexical_key(target.value), target.attr].append(value)
        mutation = not isinstance(target, ast.Name) or isinstance(node, ast.Call)
        indices = []
        while isinstance(target, (ast.Subscript, ast.Attribute)):
            if isinstance(target, ast.Subscript):
                indices.append(target.slice)
            target = target.value
        if not isinstance(target, ast.Name):
            return
        key = lexical_key(target)
        parent = parents[node]
        if indices and value is not None:
            # The receiver's indices select the changed element. Resolve them
            # with the RHS before crossing a scope or propagating aliases.
            value = ast.Tuple(elts=[value, *indices])
        selection = parent.context_expr if isinstance(parent, ast.withitem) else value
        if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Del):
            selection = ast.Tuple(elts=indices)
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load) and value is None:
            # A saved mutator still invalidates scalar reconstruction. For
            # membership, collect its actual arguments after indexing calls.
            selection = ast.Tuple(elts=indices, lineno=node.lineno)
            saved_mutations[node] = selection
        annotation = isinstance(parent, ast.AnnAssign) and parent.value is None
        if target not in fixed_indices and not annotation:
            flow.writes[control_key(scope, target)].append(selection)
        if not annotation:
            cell_write(scope, target.id, selection)
        if outer_write(key, scope):
            simple = False
            value = outer_value(scope, value)
        if mutation:
            mutations.append((key, node, value))
            if value is not None:
                for source in ast.walk(value):
                    if isinstance(source, ast.Name) and isinstance(source.ctx, ast.Load):
                        stored.append((key, (lexical_key(source), control_key(scope, source), None, value)))
        elif isinstance(node, ast.Name) and value is not None:
            # Iteration, selection and shallow copies can share elements
            # with any of the containers read by the expression.
            for source in ast.walk(value):
                if isinstance(source, ast.Name) and isinstance(source.ctx, ast.Load):
                    containers[key].add((lexical_key(source), control_key(scope, source), source, value))
                elif source is not value and isinstance(source, collection):
                    nested.add(key)
            if mutable_result(value):
                mutable.add(key)
            elif isinstance(value, ast.Name) and isinstance(parents[node], (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
                aliases.append((key, lexical_key(value), control_key(scope, target), control_key(scope, value)))
        assignments.setdefault(key, []).append((node.lineno, value, simple))

    for node in ast.walk(tree):
        if isinstance(node, ast.Global):
            globals_by_scope.setdefault(scope_of(node), set()).update(node.names)
        elif isinstance(node, ast.Nonlocal):
            nonlocals.setdefault(scope_of(node), set()).update(node.names)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            if node not in comprehension_targets:
                locals_by_scope.setdefault(scope_of(node), set()).add(node.id)
        elif isinstance(node, ast.arg):
            scope = scope_of(node)
            locals_by_scope.setdefault(scope, set()).add(node.arg)
            formals.add((getattr(scope, "name", "<lambda>"), node.arg))
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for item in node.names:
                bound = item.asname or item.name.split(".")[0]
                shadowed.add(bound)
                cell_write(scope_of(node), bound, None)
                if (item.name if isinstance(node, ast.Import) else node.module) == "math":
                    scope = scope_of(node)
                    locals_by_scope.setdefault(scope, set()).add(bound)
                    math_imports.add((scope, bound))
                if isinstance(node, ast.Import):
                    flow.imports[item.asname or item.name] = (item.name, None)
                elif node.module:
                    flow.imports[item.asname or item.name] = (node.module, item.name)
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar, ast.MatchMapping)):
            # These targets are strings, not Name(Store) nodes. A capture can
            # replace a scalar even when its current numeric value is unchanged.
            bound = node.rest if isinstance(node, ast.MatchMapping) else node.name
            if bound is not None:
                shadowed.add(bound)
                scope = scope_of(node)
                locals_by_scope.setdefault(scope, set()).add(bound)
                implicit_writes.append((scope, bound, node.lineno))
        elif isinstance(node, ast.Lambda):
            flow.functions["<lambda>"].append(node)
        elif isinstance(node, ast.ClassDef):
            flow.classes[node.name] = node
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            flow.functions[node.name].append(node)
            flow.function_parents[node] = scope_of(parents[node])
            locals_by_scope.setdefault(flow.function_parents[node], set()).add(node.name)
            if parents[node] is tree and any(
                    isinstance(d, ast.Attribute) and d.attr == "cell" for d in node.decorator_list):
                inputs = {arg.arg for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)}
                flow.cell_inputs[node] = inputs
                flow.cell_helpers.update((s, inputs) for s in node.body if isinstance(s, ast.FunctionDef))
            if isinstance(parents[node], ast.ClassDef) and not any(
                    isinstance(d, ast.Name) and d.id == "staticmethod" for d in node.decorator_list):
                flow.methods[node] = parents[node]
        elif isinstance(node, ast.Assert) or (isinstance(node, ast.If) and not node.orelse
                                             and all(isinstance(s, ast.Raise) for s in node.body)):
            flow.validations[node.test] = guard_scope(node)
        elif isinstance(node, (ast.If, ast.While, ast.IfExp)):
            controls.append(node.test)
        elif isinstance(node, ast.Match):
            controls.append(node.subject)
            controls.extend(case.guard for case in node.cases if case.guard is not None)
        elif isinstance(node, (ast.Return, ast.Yield, ast.YieldFrom)):
            flow.results[scope_of(node)].append(node.value)
        elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Del):
            controls.append(node.slice)
        elif isinstance(node, ast.comprehension):
            controls.extend(node.ifs)
        elif isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
            # Iterables see earlier targets only. Filters and the body see
            # the latest binding, which can shadow an outer index.
            active = {}
            for gen in node.generators:
                visible_targets[gen.iter] = active
                active = active.copy()
                active.update((n.id, n) for n in ast.walk(gen.target) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
                for condition in gen.ifs:
                    visible_targets[condition] = active
            for expr in (node.key, node.value) if isinstance(node, ast.DictComp) else (node.elt,):
                visible_targets[expr] = active
        if isinstance(node, ast.FunctionDef) and not node.decorator_list:
            body = node.body[1:] if ast.get_docstring(node, clean=False) is not None else node.body
            if len(body) == 1 and isinstance(body[0], ast.Return) and body[0].value is not None:
                returns[node.lineno] = body[0].value
    # Only discard an index's link to sibling values for unshadowed builtins
    # and literal, fixed-size sequences. Keep the original iterator for aliasing.
    shadowed.update(flow.functions, flow.classes)
    implicit_bindings = shadowed.copy()
    shadowed.update(name for names in locals_by_scope.values() for name in names)
    for gen in (n for n in parents if isinstance(n, ast.comprehension)):
        call, target = gen.iter, gen.target
        if (not isinstance(call, ast.Call) or not isinstance(call.func, ast.Name)
                or "*" in shadowed or call.func.id in shadowed or call.keywords or gen.is_async
                or not isinstance(target, (ast.List, ast.Tuple))
                or not all(isinstance(t, ast.Name) for t in target.elts)):
            continue
        if call.func.id == "enumerate" and len(target.elts) == 2 and len(call.args) == 1:
            items = call.args[0]
            if isinstance(items, (ast.List, ast.Tuple)) and not any(isinstance(v, ast.Starred) for v in items.elts):
                fixed_indices.add(target.elts[0])
        elif call.func.id == "zip" and len(target.elts) == len(call.args) and "range" not in shadowed:
            ranges = []
            for name, items in zip(target.elts, call.args):
                if (isinstance(items, ast.Call) and isinstance(items.func, ast.Name) and items.func.id == "range"
                        and not items.keywords and all(isinstance(v, ast.Constant) for v in items.args)):
                    ranges.append(name)
                elif not isinstance(items, (ast.List, ast.Tuple)) or any(isinstance(v, ast.Starred) for v in items.elts):
                    break
            else:
                fixed_indices.update(ranges)
    index_names = {n.id for n in comprehension_targets}
    # Index actual reads, never infer a coefficient from a captured coordinate.
    for loop in (n for n in parents if isinstance(n, ast.For) and isinstance(n.target, ast.Name)):
        if loop.target.id in implicit_bindings or "*" in implicit_bindings:
            continue
        iterator = loop.iter
        if isinstance(iterator, (ast.Tuple, ast.List)) and iterator.elts:
            items = iterator.elts
        elif (isinstance(iterator, ast.Call) and isinstance(iterator.func, ast.Name)
              and iterator.func.id == "range" and "range" not in shadowed
              and not iterator.keywords and 1 <= len(iterator.args) <= 3):
            items = iterator.args
        else:
            continue
        choices = []
        for item in items:
            value = item.operand if isinstance(item, ast.UnaryOp) and isinstance(item.op, (ast.UAdd, ast.USub)) else item
            if not isinstance(value, ast.Constant) or type(value.value) is not int:
                break
            choices.append(ast.literal_eval(item))
        else:
            if isinstance(iterator, ast.Call):
                if len(choices) == 3 and choices[2] == 0:
                    continue
                choices = range(*choices)
            key = lexical_key(loop.target)
            pending = list(loop.body)
            while pending:
                child = pending.pop()
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda,
                                      ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                    continue
                if (isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load)
                        and child.id == loop.target.id and lexical_key(child) == key):
                    flow.loop_coefficients[child] = loop, key, choices
                pending.extend(ast.iter_child_nodes(child))
    mutating_methods = {
        "append", "extend", "insert", "update", "setdefault", "add", "__setitem__",
        "reverse", "sort", "pop", "remove", "clear", "__delitem__", "__iadd__", "__imul__",
    }
    # Resolve only after all global/nonlocal declarations have been indexed.
    for scope, name, line in implicit_writes:
        key = owner(scope, name)
        flow.writes[key].append(None)
        assignments.setdefault(key, []).append((line, None, False))
        cell_write(scope, name, None)
    reads = Counter()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
            scope = scope_of(node)
            flow.names[node] = control_key(scope, node)
            reads[lexical_key(node)] += 1
        if isinstance(node, (ast.Name, ast.Subscript, ast.Attribute)) and isinstance(node.ctx, (ast.Store, ast.Del)):
            target = node
            while isinstance(parents[target], (ast.List, ast.Tuple, ast.Starred)):
                target = parents[target]
            statement = parents[target]
            scope = scope_of(statement)
            value = None
            simple = False
            if isinstance(statement, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.NamedExpr)):
                value = statement.value
                block = parents[statement]
                while isinstance(block, (ast.With, ast.AsyncWith)):
                    block = parents[block]
                if target is node and isinstance(node, ast.Name) and isinstance(statement, (ast.Assign, ast.AnnAssign)):
                    simple = block if isinstance(block, ast.For) and statement.lineno <= block.body[-1].end_lineno else block is scope
            elif isinstance(statement, (ast.For, ast.AsyncFor, ast.comprehension)):
                value = statement.iter
                # Unpacked scalar loop targets do not alias the container.
                # Keep the possible values and their loop for fixed grid sizes.
                if isinstance(statement, ast.For) and isinstance(value, (ast.Tuple, ast.List)):
                    items = value.elts
                    if (isinstance(target, (ast.Tuple, ast.List)) and node in target.elts
                            and not any(isinstance(t, ast.Starred) for t in target.elts)
                            and all(isinstance(row, (ast.List, ast.Tuple)) and len(row.elts) == len(target.elts)
                                    and not any(isinstance(t, ast.Starred) for t in row.elts) for row in items)):
                        items = [row.elts[target.elts.index(node)] for row in items]
                    # Signed literals are scalars even when the iterator is a
                    # list. Passing the index to another call cannot mutate it.
                    items = [ast.Constant(value=ast.literal_eval(v))
                             if isinstance(v, ast.UnaryOp) and isinstance(v.op, (ast.UAdd, ast.USub))
                             and isinstance(v.operand, ast.Constant) and type(v.operand.value) in (int, float)
                             and abs(v.operand.value) <= float_info.max else v for v in items]
                    if items and all(isinstance(item, ast.Constant) for item in items):
                        value = ast.Tuple(elts=items)
                        flow.loop_bounds[value] = statement
            if (isinstance(statement, ast.Assign) and isinstance(value, (ast.Tuple, ast.List))
                    and isinstance(target, (ast.Tuple, ast.List)) and node in target.elts
                    and len(value.elts) == len(target.elts) and not any(isinstance(v, ast.Starred) for v in value.elts)):
                value = value.elts[target.elts.index(node)]
            write(node, node, value, simple)
        if isinstance(node, ast.Call):
            flow.call_guards[node] = guard_scope(node)
            name = getattr(node.func, "attr", getattr(node.func, "id", None))
            calls.setdefault(node.lineno, []).append((name, node))
            if isinstance(node.func, ast.Attribute) and name in mutating_methods:
                write(node, node.func.value, ast.Tuple(elts=[*node.args, *(k.value for k in node.keywords)]))
        elif isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load) and node.attr in mutating_methods:
            parent = parents[node]
            if not (isinstance(parent, ast.Call) and parent.func is node):
                # A saved or passed bound method can mutate its receiver later.
                write(node, node, None)
    for method, selection in saved_mutations.items():
        assignment = parents[method]
        if isinstance(assignment, ast.Assign) and len(assignment.targets) == 1 and isinstance(assignment.targets[0], ast.Name):
            key = lexical_key(assignment.targets[0])
            invocations = [call for line in calls.values() for _, call in line
                           if isinstance(call.func, ast.Name) and flow.names[call.func] == key]
            if len(invocations) == reads[key] and len(flow.writes[key]) == 1:
                for call in invocations:
                    selection.elts.extend(call.args)
                    selection.elts.extend(kw.value for kw in call.keywords)
                continue
        # The bound method escaped. Its eventual arguments are unknown.
        selection.elts.append(method)
    # Sharing a mutable object or passing it to an opaque function invalidates
    # the initializer as proof of its later contents.
    for alias, original, _, _ in aliases:
        if original in mutable:
            mutable.add(alias)
            assignments[original].append((0, None, False))
    # Passing a number selected from a flat list cannot mutate that list.
    # Include rows named separately and reached through intermediate aliases.
    users = defaultdict(set)
    for key, sources in containers.items():
        for source, _, _, _ in sources:
            users[source].add(key)
    pending = list(mutable | nested)
    while pending:
        for key in users[pending.pop()] - nested:
            nested.add(key)
            pending.append(key)
    for line in calls.values():
        for name, call in line:
            if (isinstance(call.func, ast.Name) and name in
                    ("len", "enumerate", "zip", "sorted", "tuple", "list", "sum", "min", "max", "print")
                    and lexical_key(call.func) not in assignments):
                continue
            # Track what reaches the callee: the value, its items (*) or
            # its mapping values (**). A shallow copy exposes only items.
            pending = [(arg, "") for arg in call.args]
            pending.extend((kw.value, "" if kw.arg is not None else "**") for kw in call.keywords)
            passed.update(arg for arg, _ in pending)
            expanded_mappings = set()
            while pending:
                arg, unpack = pending.pop()
                if isinstance(arg, ast.Starred):
                    arg, unpack = arg.value, "*"
                if isinstance(arg, ast.IfExp):
                    pending.extend(((arg.body, unpack), (arg.orelse, unpack)))
                    continue
                if (isinstance(arg, ast.Call) and isinstance(arg.func, ast.Name)
                        and arg.func.id in ("list", "tuple") and len(arg.args) == 1 and not arg.keywords
                        and lexical_key(arg.func) not in assignments):
                    pending.append((arg.args[0], "*"))
                    continue
                if isinstance(arg, (ast.List, ast.Tuple, ast.Set)):
                    pending.extend((item, "") for item in arg.elts)
                    continue
                if isinstance(arg, ast.Dict):
                    if unpack != "**":
                        pending.extend((key, "") for key in arg.keys if key is not None)
                    if unpack != "*":
                        pending.extend((item, "" if key is not None else "**")
                                       for key, item in zip(arg.keys, arg.values))
                    continue
                if unpack == "**" and isinstance(arg, ast.Name):
                    key = lexical_key(arg)
                    if key not in expanded_mappings:
                        expanded_mappings.add(key)
                        pending.extend((value, "**") for _, value, _ in assignments.get(key, ())
                                       if isinstance(value, ast.Dict))
                    continue
                base = arg
                while isinstance(base, ast.Subscript):
                    base = base.value
                if isinstance(base, ast.Name):
                    scope = scope_of(base)
                    key = lexical_key(base)
                    direct = not unpack and arg is base
                    # Only this exact argument is exempt from its own escape.
                    flow.call_arguments[call].add(base)
                    if key in formals:
                        flow.escapes[key].add(base)
                    if key in mutable and (direct or key in nested):
                        assignments[key].append((base, None, False))
                        if direct:
                            flow.consumers[control_key(scope, base)].add(call)
                    if key in containers:
                        mutations.append((key, base, None))
    # A call through a list alias can change its original as well. The
    # aliases are recorded in source order, so unwind chains in reverse.
    for _, _, alias, original in reversed(aliases):
        if alias != original and alias in flow.consumers:
            flow.consumers[original].update(flow.consumers[alias])
    # Storing a row creates a route for later writes, but does not itself
    # mutate that row or make a scalar list a nested container.
    for key, link in stored:
        containers[key].add(link)

    def passed_inside(source, binding):
        while source is not binding:
            if source in passed:
                return True
            source = parents[source]
        return False

    # A helper can return fresh but mutable rows. Only inline an initializer
    # with one consumer and no aliases, including storage in another container.
    shared = {key for links in containers.values() for key, _, source, binding in links
              if source is None or not passed_inside(source, binding)}
    for key, writes in assignments.items():
        for _, value, simple in writes:
            if not simple or value is None:
                continue
            statement = parents[value]
            if (reads[key] != 1 or key in shared
                    or (isinstance(statement, ast.Assign) and len(statement.targets) != 1)):
                flow.shared_values.add(value)

    for key, location, value in mutations:
        pending, visited = [key], {key}
        while pending:
            for container, control, source, binding in containers.get(pending.pop(), ()):
                escape = isinstance(location, ast.Name)
                # A call outside the binding (e.g. around a comprehension)
                # does not account for escapes of its iteration variable.
                if source is None:
                    # Rebinding an attribute does not modify objects stored
                    # in the receiver's other fields.
                    if escape or binding is value or (isinstance(location, ast.Attribute) and not isinstance(location.ctx, ast.Load)):
                        continue
                elif escape and passed_inside(source, binding):
                    continue
                if container in visited:
                    continue
                visited.add(container)
                pending.append(container)
                if escape and container in formals:
                    flow.escapes[container].add(location)
                elif (container in mutable and (not escape or container in nested)) or container in formals:
                    scope = scope_of(location)
                    propagated = outer_value(scope, value) if outer_write(container, scope) else value
                    assignments.setdefault(container, []).append((location if escape else location.lineno, propagated, False))
                    # Preserve the saved method's arguments (or its opaque
                    # escape) through aliases, without making scalars traceable.
                    flow.writes[control].append(saved_mutations.get(location, value))
    # A namespace read (including names=globals()) is not a write. Follow
    # simple aliases of the live module dict, never copies or vars(object).
    if any(scope == "<module>" and name in ("globals", "locals", "vars", "exec")
           for scope, name in flow.names.values()):
        live = {n for n in parents if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                and not n.args and not n.keywords and flow.names.get(n.func) == ("<module>", n.func.id)
                and (n.func.id == "globals" or n.func.id in ("locals", "vars") and scope_of(n) is tree)
                and n.func.id not in flow.functions and ("<module>", n.func.id) not in assignments}
        bindings = {key for key, values in flow.writes.items() if any(v in live for v in values)}
        while more := {dst for dst, src, _, _ in aliases if src in bindings} - bindings:
            bindings.update(more)
        live.update(n for n, key in flow.names.items() if key in bindings)
        for n in parents:
            if isinstance(n, ast.Subscript) and n.value in live and isinstance(n.ctx, (ast.Store, ast.Del)):
                stmt = parents[n]
                key = n.slice.value if isinstance(n.slice, ast.Constant) else None
                value = stmt.value if isinstance(stmt, (ast.Assign, ast.AnnAssign, ast.AugAssign)) else None
                flow.namespace_inputs.add(key if value is not None else None)
                if value is None:
                    continue
                for v in ast.walk(value):
                    if isinstance(v, ast.Name) and flow.names.get(v) == ("<module>", v.id):
                        if not (isinstance(parents[v], ast.Call) and parents[v].func is v and v.id not in shadowed
                                and v.id in ("min", "max", "abs", "round", "int", "float")):
                            flow.namespace_inputs.add(v.id)
                    elif not isinstance(v, (ast.Constant, ast.Load, ast.BinOp, ast.operator, ast.UnaryOp,
                                            ast.unaryop, ast.Call)):
                        flow.namespace_inputs.add(None)
                        break
            elif isinstance(n, ast.AugAssign) and isinstance(n.target, ast.Name) and lexical_key(n.target) in bindings:
                flow.namespace_inputs.add(None)
            elif isinstance(n, ast.Call):
                if (isinstance(n.func, ast.Attribute) and n.func.value in live
                        and n.func.attr in mutating_methods | {"popitem", "__ior__"}):
                    flow.namespace_inputs.add(None)
                if (flow.names.get(n.func) == ("<module>", "exec")
                        and (len(n.args) < 2 or any(v in live for v in n.args[1:])
                             or isinstance(n.args[1], ast.Constant) and n.args[1].value is None)):
                    flow.namespace_inputs.add(None)
    validation_tests = set(flow.validations)
    iterators = []
    for node in parents:
        if isinstance(node, (ast.Subscript, ast.BinOp, ast.AugAssign, ast.UnaryOp)):
            # Indexing and arithmetic can select the exception path without
            # an explicit predicate. Propagate through protected callers too.
            scope = guard_scope(node)
            if scope is not tree:
                flow.validations[node] = scope
        elif isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension, ast.BoolOp)) or (
                isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "range"):
            parent = node
            while parent in parents and parent not in validation_tests:
                parent = parents[parent]
            if parent in validation_tests:
                continue
            if isinstance(node, ast.comprehension):
                expression = parents[node]
                consumer = parents.get(expression)
                # A reduction reads the values. Its use as a predicate is
                # tracked separately, as are assignments inside the generator.
                if (isinstance(consumer, ast.Call) and isinstance(consumer.func, ast.Name)
                        and consumer.func.id in ("all", "any", "sum") and consumer.func.id not in shadowed
                        and "*" not in shadowed and measurement(expression)):
                    continue
                iterators.append(node.iter)
            elif isinstance(node, ast.BoolOp):
                # A skipped operand can write the result even if its value is discarded.
                for i in range(len(node.values) - 1, 0, -1):
                    if any(isinstance(n, (ast.NamedExpr, ast.Call, ast.Await, ast.Yield, ast.YieldFrom))
                           for n in ast.walk(node.values[i])):
                        controls.extend(node.values[:i])
                        break
            elif isinstance(node, ast.Call):
                iterators.append(node)
            else:
                iterators.append(node.iter)

    # Resolve after indexing writes, including mutations of named grids.
    seen_iterators = set()
    while iterators:
        expr = iterators.pop()
        if expr in seen_iterators:
            continue
        seen_iterators.add(expr)
        # Only the number of iterations is a control here. A coordinate in a
        # fixed array still belongs to the operation that reads that coordinate.
        if isinstance(expr, ast.Name):
            writes = flow.writes.get(flow.names[expr], ())
            if (len(writes) == 1 and isinstance(writes[0], (ast.Tuple, ast.List, ast.ListComp, ast.Call))
                    and isinstance(parents.get(writes[0]), (ast.Assign, ast.AnnAssign))):
                iterators.append(writes[0])
                continue
        if isinstance(expr, (ast.Tuple, ast.List)):
            iterators.extend(item.value for item in expr.elts if isinstance(item, ast.Starred))
        elif isinstance(expr, (ast.ListComp, ast.GeneratorExp)):
            # Each generator and filter is visited separately.
            continue
        elif isinstance(expr, ast.Subscript) and isinstance(expr.slice, ast.Slice):
            controls.append(expr.slice)
            iterators.append(expr.value)
        elif (isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name)
              and expr.func.id not in shadowed and "*" not in shadowed
              and expr.func.id in ("enumerate", "zip", "reversed", "list", "tuple", "range")
              and all(not isinstance(arg, ast.Starred) for arg in expr.args)
              and all(kw.arg in ("start", "strict") for kw in expr.keywords)):
            if expr.func.id == "range":
                for arg in expr.args:
                    if (isinstance(arg, ast.Call) and isinstance(arg.func, ast.Name) and arg.func.id == "len"
                            and "len" not in shadowed and len(arg.args) == 1 and not arg.keywords):
                        iterators.append(arg.args[0])
                    else:
                        controls.append(arg)
            else:
                iterators.extend(expr.args[:1] if expr.func.id == "enumerate" else expr.args)
        else:
            controls.append(expr)
    math_bindings = {owner(scope, name) for scope, name in math_imports}
    # Use lexical bindings even in methods, where control keys also model
    # instance state. A restored module cannot reveal a star import's exports.
    math_reads = set()
    if math_bindings:
        wildcard = ("<module>", "*") in math_bindings
        for node in flow.names:
            key = lexical_key(node)
            if key in math_bindings or (wildcard and key[0] == "<module>"):
                math_reads.add(node)
        flow.math_members = _math_members(tree, parents, flow, math_reads, assignments)
    # A list passed to several calls still escapes by default. Index only
    # straight-line, direct grid reads for later confirmation by the recorder.
    if not flow.namespace_inputs:
        for key in mutable:
            writes = assignments.get(key, ())
            if len(writes) < 3 or reads[key] != len(writes) - 1:
                continue
            _, row, simple = writes[0]
            if (simple is not True or not isinstance(row, ast.List) or not row.elts
                    or not all(isinstance(p, ast.Tuple) and len(p.elts) == 3 for p in row.elts)
                    or not all(_linear(x) is not None for p in row.elts for x in p.elts)):
                continue
            statement = parents[row]
            block = parents[statement]
            if (not isinstance(statement, ast.Assign) or len(statement.targets) != 1
                    or not isinstance(block, (ast.Module, ast.FunctionDef, ast.With))):
                continue
            sites = {}
            for read, value, _ in writes[1:]:
                if not isinstance(read, ast.Name) or value is not None:
                    break
                grid = parents[read]
                call = parents[grid]
                if (not isinstance(grid, (ast.List, ast.Tuple)) or not isinstance(call, ast.Call)
                        or call in sites or call.args != [grid] or call.keywords
                        or not isinstance(call.func, ast.Attribute) or not isinstance(call.func.value, ast.Name)
                        or not isinstance(parents[call], ast.Assign) or parents[parents[call]] is not block):
                    break
                sites[call] = read
            else:
                start = block.body.index(statement) + 1
                uses = block.body[start:start + len(sites)]
                if len(uses) != len(sites) or not all(
                        isinstance(s, ast.Assign) and len(s.targets) == 1 and isinstance(s.targets[0], ast.Name)
                        and s.value in sites for s in uses):
                    continue
                # No calls, selections, unpacking or other evaluation between
                # the initializer and its reads except plain scalar arithmetic.
                allowed = (ast.List, ast.Tuple, ast.Load, ast.Name, ast.Constant, ast.BinOp, ast.UnaryOp,
                           ast.Add, ast.Sub, ast.Mult, ast.Div, ast.USub, ast.UAdd)
                if any(not isinstance(n, allowed) for call in sites for n in ast.walk(call.args[0])):
                    continue
                consumers = frozenset(sites)
                for call, read in sites.items():
                    flow.row_reads[read] = row, consumers
    # Only a direct argument in the loop body can witness the current row.
    # Keep the full iterator in writes for controls and all unresolved uses.
    if (not flow.namespace_inputs and "*" not in implicit_bindings
            and any(isinstance(n, ast.For) and isinstance(n.target, (ast.Tuple, ast.List)) for n in parents)
            and not any(isinstance(n, ast.Attribute) and n.attr in ("f_locals", "f_globals", "_getframe", "currentframe")
                        or isinstance(n, ast.Name) and n.id in ("exec", "eval", "globals", "locals", "vars")
                        for n in parents)):
        # Defaults and decorators execute in the enclosing frame, even though
        # their NamedExpr nodes sit under the new definition in the AST.
        row_conflicts = implicit_bindings | {n.target.id for n in parents if isinstance(n, ast.NamedExpr)}
        row_loops = {loop: (loop, scope_of(loop), row_conflicts) for loop in parents
                     if isinstance(loop, ast.For) and isinstance(loop.target, (ast.List, ast.Tuple))
                     and isinstance(loop.iter, (ast.List, ast.Tuple)) and loop.iter.elts
                     and all(isinstance(t, ast.Name) and t.id not in row_conflicts
                             and lexical_key(t) not in formals for t in loop.target.elts)
                     and all(isinstance(r, (ast.Tuple, ast.List)) and len(r.elts) == len(loop.target.elts)
                             and not any(isinstance(v, ast.Starred) for v in r.elts) for r in loop.iter.elts)}
        for call, arguments in flow.call_arguments.items():
            child = call
            while child in parents:
                parent = parents[child]
                if isinstance(parent, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Lambda,
                                       ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
                    break
                if isinstance(parent, ast.For):
                    if parent in row_loops and child in parent.body:
                        for read in arguments:
                            if read in call.args or any(k.arg and k.value is read for k in call.keywords):
                                flow.unpacked_reads[read] = row_loops[parent]
                    break
                child = parent
    # A computed list may be mutated through another reference. Accept only
    # one consumer plus length checks, with no alternative definitions.
    # A namespace lookup can leak a list without a lexical read. A method
    # checked at consumption might already have been restored. Require a
    # closed modeling context for this optional selector proof.
    dynamic_names = {"globals", "locals", "vars", "exec", "eval", "setattr", "delattr", "getattr", "__builtins__",
                     "__import__", "__dict__", "__globals__", "__setattr__", "__delattr__", "f_globals", "f_locals"}
    dynamic_access = any(
        isinstance(n, ast.Name) and n.id in dynamic_names
        or isinstance(n, ast.alias) and n.name in dynamic_names
        or isinstance(n, ast.Attribute) and (not isinstance(n.ctx, ast.Load) or n.attr in dynamic_names)
        or isinstance(n, ast.Subscript) and not isinstance(n.ctx, ast.Load)
        or isinstance(n, ast.withitem) and not propagates_errors(n.context_expr)
        or isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and n.decorator_list
        for n in parents)
    if not dynamic_access and not flow.namespace_inputs and not {"*", "enumerate", "len"}.intersection(shadowed):
        length_reads = Counter(flow.names[n.args[0]] for n in parents if isinstance(n, ast.Call)
                               and isinstance(n.func, ast.Name) and n.func.id == "len" and len(n.args) == 1
                               and not n.keywords and n.args[0] in flow.names)
        for read, key in flow.names.items():
            writes = assignments.get(key, ())
            if (not writes or writes[0][2] is not True
                    or (writes[1:] != [(read, None, False)] if key in mutable else len(writes) != 1)
                    or not isinstance(writes[0][1], (ast.ListComp, ast.List, ast.Call))
                    or not isinstance(parents[writes[0][1]], ast.Assign) or len(parents[writes[0][1]].targets) != 1):
                continue
            query = writes[0][1]
            if query.end_lineno >= read.lineno:
                continue
            if reads[key] == 1 + length_reads[key]:
                flow.edge_queries[read] = query
    return calls, assignments, returns, math_reads, flow


def _control_inputs(entry, declared, helpers):
    """Follow control inputs through local writes and calls, including untaken branches."""
    entry = Path(entry).resolve()
    root = entry.parent
    files, links, pending = {}, defaultdict(set), set()

    def load(path):
        if path in files:
            return files[path]
        calls, _, returns, _, flow = _source_calls("".join(linecache.getlines(str(path))))
        if path != entry:
            for definitions in flow.functions.values():
                for definition in definitions:
                    if definition.lineno in returns and isinstance(definition, ast.FunctionDef):
                        helpers[str(path), definition.lineno] = definition, returns[definition.lineno], flow
        files[path] = flow

        def dependencies(expr):
            if expr is None:
                return set()
            # A sentinel check on an accumulating shape does not test its dimensions.
            if (isinstance(expr, ast.Compare) and isinstance(expr.left, ast.Name) and len(expr.ops) == 1
                    and isinstance(expr.ops[0], (ast.Is, ast.IsNot))
                    and any(isinstance(x, ast.Constant) and x.value is None for x in (expr.left, *expr.comparators))):
                return set()
            return {(path, n, None) if isinstance(n, ast.Call) else (path, *flow.names[n])
                    for n in ast.walk(expr) if isinstance(n, ast.Call) or n in flow.names}

        def resolve(func):
            name = getattr(func, "attr", getattr(func, "id", None))
            base = func.value if isinstance(func, ast.Attribute) else func
            if not isinstance(base, ast.Name) or base.id not in flow.imports:
                return path, flow, name
            module_name, member = flow.imports[base.id]
            relative = Path(*module_name.split("."))
            local = next((p for directory in (path.parent, root) for p in
                          (directory / relative.with_suffix(".py"), directory / relative / "__init__.py")
                          if p.is_file() and p.resolve().is_relative_to(root)), None)
            if local is None:
                return None
            module = local.resolve()
            return module, load(module), member or name

        def builder(func):
            if not isinstance(func, ast.Attribute):
                return None
            base = func.value
            if isinstance(base, ast.Name):
                values = flow.writes.get(flow.names.get(base), ())
                if len(values) != 1:
                    return None
                base = values[0]
            if isinstance(base, ast.Call) and (resolved := resolve(base.func)):
                module, target, name = resolved
                if name in target.classes:
                    return module, target, target.classes[name], base
            return None

        if path == entry and flow.namespace_inputs:
            # Only direct declarations have a closed set of inputs. None marks
            # an opaque write. A temporary could hide another dynamic lookup.
            affected = flow.namespace_inputs if flow.namespace_inputs.issubset(declared) else declared
            pending.update((path, "<module>", name) for name in affected)
        for condition in flow.controls:
            pending.update(dependencies(condition))
        for condition, scope in flow.validations.items():
            (pending if scope is None else links[path, scope, "<raises>"]).update(dependencies(condition))
        for definition, expressions in flow.results.items():
            for expr in expressions:
                links[path, definition, None].update(dependencies(expr))
        for key, writes in flow.writes.items():
            for expr in writes:
                links[(path, *key)].update(dependencies(expr))
        # A control can consume an omitted argument, including in a helper
        # reached through an alias. Keep explicit call edges as well.
        for name, definitions in flow.functions.items():
            for definition in definitions:
                scope = definition if definition in flow.methods else name
                args = definition.args
                positional = (*args.posonlyargs, *args.args)
                for formal, default in zip(reversed(positional), reversed(args.defaults)):
                    links[path, scope, formal.arg].update(dependencies(default))
                for formal, default in zip(args.kwonlyargs, args.kw_defaults):
                    if default is not None:
                        links[path, scope, formal.arg].update(dependencies(default))
        # The notebook runtime passes each cell input by name, without a
        # Python call site. Follow only the input reached by a control.
        for cell, inputs in flow.cell_inputs.items():
            for name in inputs:
                for expr in flow.cell_writes.get(name, ()):
                    links[path, cell.name, name].update(dependencies(expr))
        for line in calls.values():
            for _, call in line:
                resolved = resolve(call.func)
                scope = flow.call_guards[call]
                failures = pending if scope is None else links[path, scope, "<raises>"]
                if resolved is None:
                    if not isinstance(scope, ast.Module):
                        failures.update(dependencies(call))
                    continue
                module, target, name = resolved
                cls = target.classes.get(name)
                receiver = builder(call.func)
                if receiver:
                    module, target, cls, constructor = receiver
                elif cls:
                    name = "__init__"
                definitions = target.functions.get(name, ())
                if cls:
                    definitions = [d for d in definitions if target.methods.get(d) is cls]
                if not definitions and not isinstance(scope, ast.Module):
                    failures.update(dependencies(call))
                if not definitions and (cls or module != path):
                    # An unresolved workspace builder may inspect its state as
                    # well as its arguments. Do not apply this to native APIs.
                    for invocation in ([constructor, call] if receiver else [call]):
                        for arg in [*invocation.args, *(kw.value for kw in invocation.keywords)]:
                            pending.update(dependencies(arg))
                for definition in definitions:
                    # A predicate may read a global or closed-over dimension
                    # even when the call has no arguments.
                    links[path, call, None].add((module, definition, None))
                    failures.add((module, definition, "<raises>"))
                    bound = definition in target.methods and (cls is not None or isinstance(call.func, ast.Attribute))
                    values = _argument_map(definition, call, bound)
                    if values is None:
                        for arg in [*call.args, *(kw.value for kw in call.keywords)]:
                            pending.update(dependencies(arg))
                        continue
                    for formal, expr in values.items():
                        scope = definition if definition in target.methods else name
                        links[(module, scope, formal)].update(dependencies(expr))
        return flow

    load(entry)
    visited, result = set(), set()
    while pending:
        key = pending.pop()
        path, scope, name = key
        visited.add(key)
        # A field or method formal may share a spelling with a script input.
        # Only its incoming writes or actual arguments establish that link.
        if path == entry and not isinstance(scope, ast.AST) and name in declared:
            result.add(name)
        pending.update(links.get(key, set()) - visited)
    return result


class _CaptureReferences(list):
    """A producer observed a run. Empty evidence differs from no observed call."""

    surface_grid_analysis_revision = 1

    def __init__(self, declared, entry):
        super().__init__()
        self.analysis_revision = CAPTURE_ANALYSIS_REVISION
        self.control_analysis_revision = 2
        self._workplane_capture = None
        self._slope_capture = None
        self._pattern_capture = None
        self.declared = set(declared)
        self.controls = set()
        self.flow = None
        self.builders = set()
        self.operand_builders = set()
        self._cell_matches = {}
        self._cell_values = {}
        self._solid_calls = {}
        self._edge_lists = {}
        self._full_edges = []
        self.helpers = {}
        if not self.declared:
            return
        self.entry = str(Path(entry).resolve())
        try:
            self.calls, _, _, _, self.flow = _source_calls("".join(linecache.getlines(self.entry)))
            self.controls = _control_inputs(entry, self.declared, self.helpers)
        except (OSError, SyntaxError, RecursionError):
            self.controls.update(self.declared)

    def observe_completed_cell(self, path, code, defs, refs, namespace):
        """Called by the notebook executor only after a cell actually succeeded."""
        if not self.flow or path != Path(self.entry) or not defs or not refs:
            return
        try:
            executed = _source_calls(code)[4]
        except (SyntaxError, RecursionError):
            return
        self.cell_scalars(None, executed, namespace=namespace, defs=defs, refs=refs)

    def cell_scalars(self, frame, executed, *, namespace=None, defs=None, refs=None):
        """A cell runs as module code, without its wrapper's formal inputs or return."""
        notebook = self.flow
        if not notebook or not executed or notebook.namespace_inputs or "*" in notebook.imports:
            return {}
        if frame is not None:
            if frame.f_code.co_name != "<module>" or frame.f_globals is not frame.f_locals:
                return {}
            namespace = frame.f_globals
        filename = frame.f_code.co_filename if frame is not None else None
        if filename is None or filename not in self._cell_matches:
            if any(name in {"globals", "locals", "vars", "exec", "eval"} for _, name in notebook.names.values()):
                return {}
            body = [ast.dump(s) for s in executed.statements]
            matches = [cell for cell in notebook.statements if isinstance(cell, ast.FunctionDef)
                       and len(cell.decorator_list) == 1 and isinstance(cell.decorator_list[0], ast.Attribute)
                       and cell.decorator_list[0].attr == "cell" and isinstance(cell.body[-1], ast.Return)
                       and not (cell.args.defaults or cell.args.kwonlyargs or cell.args.vararg or cell.args.kwarg)
                       and len(cell.body) == len(body) + 1 and [ast.dump(s) for s in cell.body[:-1]] == body]
            cell = matches[0] if len(matches) == 1 else None
            if filename is not None:
                self._cell_matches[filename] = executed, cell
        else:
            observed, cell = self._cell_matches[filename]
            if observed is not executed:
                return {}
        if cell is None:
            return {}
        returned = cell.body[-1].value
        if returned is not None and not isinstance(returned, ast.Tuple):
            return {}
        inputs = {arg.arg for arg in cell.args.args}
        # A bare return can consume earlier evidence but exports no scalars.
        outputs = {n.id for n in returned.elts if isinstance(n, ast.Name)} if returned is not None else set()
        if frame is None:
            outputs.intersection_update(defs)

        def unique(name):
            writes = notebook.cell_writes.get(name, ())
            return (len(writes) == 1 and writes[0] is not None and not notebook.writes.get(("<module>", name))
                    and name not in notebook.imports and name not in notebook.functions and name not in notebook.classes
                    and type(namespace.get(name)) in (int, float))

        # Record only already executed, unconditional scalar definitions. No
        # value inference, helper execution, or reconstruction of skipped cells.
        for statement, saved in zip(executed.statements, cell.body):
            if ((frame is not None and statement.end_lineno >= frame.f_lineno) or not isinstance(statement, ast.Assign)
                    or len(statement.targets) != 1 or not isinstance(statement.targets[0], ast.Name)
                    or not isinstance(statement.value, (ast.UnaryOp, ast.BinOp))):
                continue
            name = statement.targets[0].id
            if (name in self._cell_values or name not in outputs or name in inputs or name in self.declared or not unique(name)
                    or notebook.cell_writes[name][0] is not saved.value):
                continue
            formula = _linear(statement.value)
            if not formula or not formula[0] or not formula[0].keys() <= (inputs & self.declared):
                continue
            if frame is None and not formula[0].keys() <= refs:
                continue
            if all(unique(k) and not executed.writes.get(("<module>", k)) for k in formula[0]):
                values = {k: namespace[k] for k in (name, *formula[0])}
                self._cell_values[name] = id(namespace), values, statement.value, tuple(formula[0])

        if frame is None:
            return {}
        incoming = {}
        for name in inputs & self._cell_values.keys():
            scope, values, expr, names = self._cell_values[name]
            if scope == id(namespace) and all(namespace.get(k) is v and not executed.writes.get(("<module>", k))
                                               for k, v in values.items()):
                incoming[name] = expr, names
        return incoming

    def observe_edge_call(self, frame, result, internal=None):
        """Match one direct module-level finish to the actual edges it consumed."""
        if not self.flow:
            return
        caller = frame.f_back
        if internal is not None:
            # Only the attach performed by this finish creates a placeholder.
            if not self._edge_lists or frame.f_code.co_name != "attach_graph_node":
                return
            from ._engine.geometry import operations as ops
            if (frame.f_code is ops.attach_graph_node.__code__
                    and caller.f_code is ops._record_geo_selection_nodes.__code__
                    and caller.f_back.f_code is ops._ensure_geo_selection_node_ids.__code__):
                finish = caller.f_back.f_back
                if finish.f_code in (ops.fillet_rsolid.__code__, ops.chamfer_rsolid.__code__):
                    seq = finish.f_locals["edges"]
                    proof = self._edge_lists.get(id(seq))
                    if proof and proof[0] is seq:
                        proof[3][id(result)] = internal
            return
        if (not caller or caller.f_code.co_name != "<module>" or caller.f_code.co_filename != self.entry
                or (frame.f_code.co_name != "get_edges" and type(result).__name__ != "Solid")):
            return
        from ._engine.geometry.core import Solid, _TopologySelectionList
        calls = _calls_at(self.calls, caller, None, frame, exact_only=True)
        if len(calls) != 1 or not isinstance(calls[0].func, ast.Attribute):
            return
        call, args = calls[0], frame.f_locals
        if call.func.attr != frame.f_code.co_name or not isinstance(call.func.value, ast.Name):
            return
        if frame.f_code is Solid.get_edges.__code__:
            if (not call.args and not call.keywords and type(result) is _TopologySelectionList
                    and result._target_kind == "edge" and type(args["self"]) is Solid and result._source is args["self"]):
                self._edge_lists[id(result)] = result, call, tuple(result), {}
            return
        if type(result) is not Solid or caller.f_locals.get(call.func.value.id) is not sys.modules["cadflow"]:
            return
        self._solid_calls[call] = result
        if call.func.attr not in ("fillet_rsolid", "chamfer_rsolid") or len(call.args) < 2:
            return
        from ._engine.geometry import operations as ops
        if frame.f_code is not getattr(ops, call.func.attr).__code__:
            return
        proof = self._edge_lists.pop(id(args["edges"]), None)
        name, expr = call.args[:2]
        if not proof or proof[1] is not expr or not isinstance(name, ast.Name):
            return
        seq, _, edges, attached = proof
        scope, solid = ("<module>", name.id), args["solid"]
        writes = self.flow.writes.get(scope, ())
        if (len(writes) != 1 or self._solid_calls.get(writes[0]) is not solid
                or seq is not args["edges"] or seq._source is not solid or caller.f_locals.get(name.id) is not solid
                or sum(value is solid for value in caller.f_locals.values()) != 1
                or {n for n, key in self.flow.names.items() if key == scope} != {name, expr.func.value}):
            return
        session = ops.get_active_session()
        parent, stock = result._get_runtime("graph.node"), solid._get_runtime("graph.node")
        if (session is None or parent is None or stock is None or parent.op != "make_" + call.func.attr
                or not edges or len(args["selected_edges"]) != len(edges) or len(parent.inputs) != len(edges)+1
                or parent.inputs[0] is not stock or "input_refs" in parent.params):
            return
        selectors = []
        for edge, actual, node in zip(edges, args["selected_edges"], parent.inputs[1:]):
            if (edge is not actual or node is not edge._get_runtime("graph.node") or node.op != "make_select_redge"
                    or len(node.inputs) != 1 or node.inputs[0] is not stock or id(edge) not in attached):
                return
            selectors.append((node, attached[id(edge)]))
        ids = [node.node_id for node, _ in selectors]
        if len(set(ids)) != len(ids) or parent.params.get("selected_edge_node_ids") != ids:
            return
        self._full_edges.append((parent, session.graph, selectors))
        return expr

    def take_workplanes(self, body, record):
        """Consume optional evidence once, only for the exact result and v2 snapshot."""
        capture, self._workplane_capture = self._workplane_capture, None
        if capture is not None and capture[0] is body and capture[1] is record:
            return capture[2]

    def take_exact_slopes(self, body, design):
        """Consume source evidence once for the observed body and its own snapshot."""
        capture, self._slope_capture = self._slope_capture, None
        if (capture is not None and capture[0] is body and capture[1] is design
                and self.analysis_revision == 4 and self.control_analysis_revision == 2):
            return capture[2]

    def take_patterns(self, body, design):
        """Consume only the calls witnessed for this exact body and snapshot."""
        capture, self._pattern_capture = self._pattern_capture, None
        if (capture is not None and capture[0] is body and capture[1] is design
                and self.analysis_revision == 4 and self.control_analysis_revision == 2):
            _, _, rows, original, topology, parameters = capture
            if (_pattern_topology(design) != topology or design["parameters"] != parameters):
                return []
            # V2 is in dependency order. A changed ancestor invalidates its
            # descendants even if all of their own arguments still match.
            valid = set()
            for node in design["nodes"]:
                key = node["id"]
                if key in original:
                    instance, state = original[key]
                    if node is instance and _pattern_state(node) == state and valid.issuperset(node["inputs"]):
                        valid.add(key)
            return [row for row in rows if valid.issuperset(row["outputs"])]
        return []


def _selection_inputs(flow, expressions, declared, namespace, builders, *, operand_builders=(), unresolved=None, wrapper=None,
                      aliases=(), result=None, helpers=None, actuals=None):
    """Follow the choice of shapes, stopping at calls that recorded their own inputs."""
    unknown = set()
    active = set()

    def opaque(expr):
        names = unresolved(expr) if unresolved else [None]
        unknown.update(declared if None in names else names)

    def visit(expr, bindings, seen, *, consumer=False):
        if expr is None or isinstance(expr, ast.Constant):
            return
        if isinstance(expr, ast.Name):
            key = flow.names.get(expr)
            if key in seen:
                return
            seen.add(key)
            if key in bindings:
                value, outer, visited = bindings[key]
                visit(value, outer, visited)
            elif expr.id in declared:
                unknown.add(expr.id)
            elif not flow.writes.get(key):
                opaque(expr)
            for value in flow.writes.get(key, ()):
                visit(value, bindings, seen)
            # A helper can change the membership of a list in place even
            # when its return value is discarded.
            for call in flow.consumers.get(key, ()):
                visit(call, bindings, seen, consumer=True)
            return
        if isinstance(expr, (ast.List, ast.Tuple, ast.Dict, ast.Starred, ast.Subscript, ast.Slice,
                             ast.BoolOp, ast.BinOp, ast.UnaryOp, ast.Compare, ast.IfExp)):
            for child in ast.iter_child_nodes(expr):
                if isinstance(child, ast.expr):
                    visit(child, bindings, seen)
            return
        if (result is None and isinstance(expr, ast.ListComp) and expr not in flow.shared_values
                and len(expr.generators) == 1 and (expr.elt in builders or expr.elt in operand_builders)):
            # Observing f(...) once cannot prove how the callable was chosen.
            # Only a direct builder on a known, unshadowed receiver owns its
            # scalar arguments independently of the operand list.
            from .frontend import Model, Workplane
            gen, = expr.generators
            func = expr.elt.func
            targets = {n.id for n in ast.walk(gen.target) if isinstance(n, ast.Name)}
            direct = False
            if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id not in targets:
                receiver = namespace.get(func.value.id)
                if type(receiver) in (Model, Workplane):
                    method = getattr_static(receiver, func.attr, None)
                    direct = (type(method) is FunctionType and getattr(method, "_cadflow_recorded", False)
                              and method is getattr_static(type(receiver), func.attr, None))
                elif receiver is sys.modules["cadflow"]:
                    method = getattr(receiver, func.attr, None)
                    direct = (type(method) is FunctionType and method.__name__ == func.attr
                              and (method.__module__ or "").startswith("cadflow."))
                # Frame inputs describe construction, not selection between
                # existing planes. A recorded method alone cannot prove the receiver.
                writes = flow.writes.get(flow.names.get(func.value), ())
                if direct and (writes or type(receiver) is Workplane):
                    factory = writes[0].func if len(writes) == 1 and isinstance(writes[0], ast.Call) else None
                    owner = (namespace.get(factory.value.id) if isinstance(factory, ast.Attribute)
                             and isinstance(factory.value, ast.Name) else None)
                    direct = ((type(receiver) is Workplane and type(owner) is Model and factory.attr == "workplane")
                              or (type(receiver) is Model and owner is sys.modules["cadflow"] and factory.attr == "Model")
                              or (type(receiver) is Model and isinstance(factory, ast.Name) and namespace.get(factory.id) is Model))
            if (direct and targets.isdisjoint(declared)
                    and not gen.ifs and not gen.is_async and isinstance(gen.iter, (ast.List, ast.Tuple))
                    and all(isinstance(n, (ast.Name, ast.Tuple, ast.List, ast.Store)) for n in ast.walk(gen.target))
                    and all(isinstance(n, (ast.Tuple, ast.List, ast.Load, ast.Constant, ast.UnaryOp,
                                           ast.UAdd, ast.USub)) for n in ast.walk(gen.iter))):
                return
        if (result is not None and isinstance(expr, ast.ListComp)
                and all(isinstance(g.iter, (ast.Tuple, ast.List)) and not g.ifs and not g.is_async
                        and not any(isinstance(v, ast.Starred) for v in g.iter.elts) for g in expr.generators)):
            # Fixed membership. Dimensions used by the constructor belong to its node.
            visit(expr.elt, bindings, seen)
            return
        if result is not None and isinstance(expr, ast.Attribute) and isinstance(expr.value, ast.Name):
            receiver = namespace.get(expr.value.id)
            writes = flow.field_writes.get((flow.names.get(expr.value), expr.attr))
            if writes and getattr_static(receiver, expr.attr, None) is result:
                for item in writes:
                    visit(item, bindings, seen)
                return
        if result is not None and isinstance(expr, ast.Attribute) and expr.attr == "export_step":
            visit(expr.value, bindings, seen)
            return
        if (result is not None and isinstance(expr, ast.Attribute) and expr.attr == "shape"
                and isinstance(expr.value, ast.Call) and isinstance(expr.value.func, ast.Attribute)
                and isinstance(expr.value.func.value, ast.Name)):
            from .frontend import Model
            method = expr.value.func
            if getattr_static(namespace.get(method.value.id), method.attr, None) is Model.apply:
                # The operation and its scalar arguments were already recorded.
                return
        if not isinstance(expr, ast.Call):
            opaque(expr)
            return

        func = expr.func
        if expr in builders or (builders and ast.dump(expr) in builders):
            return
        if isinstance(func, ast.Name):
            target = namespace.get(func.id, vars(builtins).get(func.id))
            if type(target) is FunctionType and target.__name__ == "<lambda>":
                definitions = [d for d in flow.functions.get("<lambda>", ())
                               if d.lineno == target.__code__.co_firstlineno]
                if len(definitions) == 1 and definitions[0] not in active:
                    definition = definitions[0]
                    values = _argument_map(definition, expr, False)
                    if values is not None:
                        local = dict(bindings)
                        for name, value in values.items():
                            local["<lambda>", name] = value, bindings, seen
                        active.add(definition)
                        visit(definition.body, local, set())
                        active.remove(definition)
                        return
            if any(target is item for item in (list, tuple, iter, next, reversed, enumerate, zip,
                                                int, float, bool, min, max, len, abs, round, range, nullcontext)):
                for arg in [*expr.args, *(kw.value for kw in expr.keywords)]:
                    visit(arg, bindings, seen)
                return
        elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            receiver = namespace.get(func.value.id)
            # A built-in list pop selects an existing shape just like indexing.
            # Keep the list's writes, escaped consumers and selector dependencies.
            if ((type(receiver) is list and func.attr == "pop")
                    or (type(receiver) is dict and func.attr in ("get", "pop"))):
                writes = flow.writes.get(flow.names.get(func.value), ())
                if (not writes and flow.names.get(func.value) not in bindings) or None in writes:
                    unknown.update(declared)
                    return
                visit(func.value, bindings, seen)
                for index in expr.args:
                    visit(index, bindings, seen)
                return
            # The public module exposes graph operations lazily via __getattr__.
            if receiver is sys.modules["cadflow"]:
                target = getattr(receiver, func.attr, None)
            else:
                target = getattr_static(receiver, func.attr, None)
        elif isinstance(func, ast.Call) and isinstance(func.func, ast.Name):
            definitions = flow.functions.get(func.func.id, ())
            if len(definitions) == 1 and definitions[0] not in active:
                definition = definitions[0]
                returned = flow.results.get(definition, ())
                values = _argument_map(definition, func, False)
                if len(returned) == 1 and isinstance(returned[0], ast.Lambda) and values is not None:
                    local = dict(bindings)
                    for name, value in values.items():
                        local[definition.name, name] = value, bindings, seen
                    active.add(definition)
                    visit(returned[0].body, local, set())
                    active.remove(definition)
                    return
            opaque(expr)
            return
        else:
            opaque(expr)
            return
        if type(target) is MethodType:
            target = target.__func__
        if type(target) is FunctionType:
            if (target.__code__ is wrapper or getattr(target, "_cadflow_recorded", False)
                    or ((target.__module__ or "").startswith("cadflow.") and not target.__name__.startswith("_")
                        and getattr(sys.modules["cadflow"], target.__name__, None) is target)):
                return
            # An imported helper can directly return a recorded constructor.
            # Check the actual function and receiver, never its spelling alone.
            if helpers and isinstance(func, ast.Name) and func.id in flow.imports:
                code = target.__code__
                definition, returned, imported = helpers.get((code.co_filename, code.co_firstlineno), (None, None, None))
                if definition and definition.name == code.co_name and isinstance(returned, ast.Subscript):
                    actual = _argument_map(definition, expr, False)
                    if actual is not None and not any(isinstance(n, ast.Call) and not (
                            isinstance(n.func, ast.Name) and n.func.id in ("int", "bool")
                            and n.func.id not in target.__globals__ and n.func.id not in actual)
                            for n in ast.walk(returned)):
                        def resolve_import(node):
                            if isinstance(node, ast.Name) and imported.names.get(node) == (definition.name, node.id) and node.id in actual:
                                visit(actual[node.id], bindings, seen)
                                return ()
                            unknown.update(declared)
                            return ()

                        unknown.update(_selection_inputs(imported, [returned], (), target.__globals__, builders,
                                                         unresolved=resolve_import))
                        return
                if (definition and definition.name == code.co_name and isinstance(returned, ast.Call)
                        and isinstance(returned.func, ast.Attribute)
                        and isinstance(returned.func.value, ast.Name)):
                    actual = _argument_map(definition, expr, False)
                    receiver = actual and actual.get(returned.func.value.id)
                    if isinstance(receiver, ast.Name):
                        method = getattr_static(namespace.get(receiver.id), returned.func.attr, None)
                        if type(method) is FunctionType and getattr(method, "_cadflow_recorded", False):
                            return
        if consumer:
            opaque(expr)
            return
        definitions = flow.functions.get(func.id, ()) if isinstance(func, ast.Name) else ()
        if len(definitions) == 1:
            definition = definitions[0]
            values = _argument_map(definition, expr, False)
            if (values is not None and definition not in active and not definition.decorator_list
                    and flow.results.get(definition)):
                local = dict(bindings)
                for name, value in values.items():
                    local[definition.name, name] = value, bindings, seen
                active.add(definition)
                for returned in flow.results[definition]:
                    visit(returned, local, set())
                active.remove(definition)
                return
        opaque(expr)

    bindings = {}
    for key, expr in (actuals or {}).items():
        bindings[key] = expr, bindings, set()
    for key, writes in aliases:
        for expr in writes:
            visit(expr, bindings, {key})
    for expr in expressions:
        visit(expr, bindings, set())
    return unknown


def _calls_at(calls, caller, name, callee, *, exact_only=False):
    line = calls.get(caller.f_lineno, ())
    code = caller.f_code
    if hasattr(code, "co_positions") and caller.f_lasti >= 0:
        # On CPython 3.11+ each two-byte instruction has its own source span.
        span = next(islice(code.co_positions(), caller.f_lasti // 2, None), None)
        exact = [c for _, c in line if (c.lineno, c.end_lineno, c.col_offset, c.end_col_offset) == span]
        if len(exact) == 1:
            return exact
    if exact_only:
        return []
    candidates = []
    for target, call in line:
        if name is None or target == name:
            candidates.append(call)
        elif isinstance(call.func, ast.Name) and callee.f_back is caller:
            # Without column information an alias is identifiable only if
            # its function is the one currently executing at this call site.
            value = caller.f_locals.get(target, caller.f_globals.get(target))
            if type(value) in (FunctionType, MethodType) and value.__code__ is callee.f_code:
                candidates.append(call)
    return candidates


def _linear(expr, *, prune_zero=False, scale_only=False, fold_literals=False):
    """Reduce a source or symbolic tree to named coefficients and a constant."""
    result = _linear_terms(expr, prune_zero, scale_only, fold_literals)
    if result is None:
        return None
    terms, offset, _ = result
    if not isfinite(offset) or any(not isfinite(scale) for scale, _ in terms.values()):
        return None
    return {name: scale for name, (scale, _) in terms.items()}, offset


def _binary_length(expr):
    """Identify a single source length scaled only by exact powers of two."""
    exponent = 0
    while isinstance(expr, ast.BinOp) and isinstance(expr.op, (ast.Mult, ast.Div)):
        operand, factor = expr.left, expr.right
        if isinstance(expr.op, ast.Mult) and isinstance(operand, ast.Constant):
            operand, factor = factor, operand
        if not (isinstance(factor, ast.Constant) and type(factor.value) in (int, float)
                and 0 < factor.value <= float_info.max):
            return None
        mantissa, power = math.frexp(factor.value)
        if mantissa != 0.5 or (isinstance(factor.value, int) and factor.value != 1 << (power - 1)):
            return None
        exponent += (power - 1) * (-1 if isinstance(expr.op, ast.Div) else 1)
        expr = operand
    if isinstance(expr, ast.Name):
        return expr.id, exponent


def _linear_terms(expr, prune_zero=False, scale_only=False, fold_literals=False):
    """Track each coefficient and its pre-cancellation magnitude separately."""
    from ._engine.foundation.expr import Const, Expr, Var

    if isinstance(expr, (ast.Name, Var)):
        name = expr.id if isinstance(expr, ast.Name) else expr.name
        return {name: (1.0, 1.0)}, 0.0, 0.0
    if isinstance(expr, (ast.Constant, Const)):
        if type(expr.value) in (int, float) and abs(expr.value) <= float_info.max:
            value = float(expr.value)
            return {}, value, abs(value)
        return None
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, (ast.UAdd, ast.USub)):
        op, args = ("neg" if isinstance(expr.op, ast.USub) else "pos"), (expr.operand,)
    elif isinstance(expr, ast.BinOp):
        op = {ast.Add: "add", ast.Sub: "sub", ast.Mult: "mul", ast.Div: "div"}.get(type(expr.op))
        args = expr.left, expr.right
    elif isinstance(expr, Expr):
        op, args = expr.op, expr.args
        # A fixed projection is a scalar factor. Never sample a variable
        # angle, even when its current value gives the same projection.
        if fold_literals and op in ("sin", "cos", "tan", "sqrt") and isinstance(args[0], Const):
            value = expr.evaluate()
            return {}, value, abs(value)
    else:
        return None
    if op not in ("pos", "neg", "add", "sub", "mul", "div"):
        return None
    left = _linear_terms(args[0], prune_zero, scale_only, fold_literals)
    if left is None or op == "pos":
        return left
    terms, offset, offset_size = left
    if op == "neg":
        return {name: (-scale, size) for name, (scale, size) in terms.items()}, -offset, offset_size
    right = _linear_terms(args[1], prune_zero, scale_only, fold_literals)
    if right is None:
        return None
    other, constant, constant_size = right
    if op in ("add", "sub"):
        # A weight may use a constant factor such as (i + 1), but a sum
        # involving a driver is not proof of a purely multiplicative rule.
        if scale_only and (terms or other):
            return None
        # A centered grid may subtract the very same dyadic length written
        # two ways. Equal sampled values or rounded coefficients are insufficient.
        if prune_zero and op == "sub" and terms and terms == other:
            length = _binary_length(args[0])
            if length is not None and length == _binary_length(args[1]):
                return {}, 0.0, 0.0
        sign = 1 if op == "add" else -1
        # Keep cancelled drivers visible. They cannot become literal factors.
        for name, (scale, size) in other.items():
            prior, prior_size = terms.get(name, (0.0, 0.0))
            total = prior + sign * scale
            # The last two operands may already have lost significant digits.
            size += prior_size
            if total and abs(total) <= 4 * float_info.epsilon * size:
                return None
            terms[name] = total, size
        offset += sign * constant
        offset_size += constant_size
        # A parent can use this constant expression as a multiplier or divisor.
        if not terms and offset and abs(offset) <= 4 * float_info.epsilon * offset_size:
            return None
        return terms, offset, offset_size
    if op == "mul" and not (terms and other):
        if other:
            terms, offset, constant = other, constant, offset
            offset_size, constant_size = constant_size, offset_size
        if prune_zero and constant == 0:
            # Only a parameter-free factor can remove a driver. A cancelled
            # parameter such as p-p still has a term and cannot enter here.
            return {}, 0.0, 0.0
        return {name: (scale * constant, size * abs(constant))
                for name, (scale, size) in terms.items()}, offset * constant, offset_size * constant_size
    if op == "div" and not other and constant:
        return {name: (scale / constant, size / abs(constant))
                for name, (scale, size) in terms.items()}, offset / constant, offset_size / abs(constant)


def _source_slope(expr, name):
    """A Fraction denotes a derivative. Plain numbers are Python constant subtrees."""
    if isinstance(expr, ast.Name):
        return Fraction(int(expr.id == name))
    if isinstance(expr, ast.Constant):
        return expr.value
    if isinstance(expr, ast.UnaryOp) and isinstance(expr.op, (ast.UAdd, ast.USub)):
        value = _source_slope(expr.operand, name)
        return -value if value is not None and isinstance(expr.op, ast.USub) else value
    if not isinstance(expr, ast.BinOp) or not isinstance(expr.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
        return None
    left = _source_slope(expr.left, name)
    right = _source_slope(expr.right, name)
    if left is None or right is None:
        return None
    a, b = isinstance(left, Fraction), isinstance(right, Fraction)
    if not a and not b:
        # In x * (2 / 3) Python rounds the factor before x participates.
        op = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
        if isinstance(expr.op, ast.Div) and not right:
            return None
        value = op[type(expr.op)](left, right)
        return value if abs(value) <= float_info.max else None
    if isinstance(expr.op, (ast.Add, ast.Sub)):
        sign = -1 if isinstance(expr.op, ast.Sub) else 1
        return (left if a else 0) + sign * (right if b else 0)
    if isinstance(expr.op, ast.Mult) and a != b:
        return Fraction(left) * Fraction(right)
    if isinstance(expr.op, ast.Div) and not b and right:
        return left / Fraction(right)


class _GridChecks(dict):
    """Keep exact source derivatives alongside grid checks, off the wire."""

    def __init__(self):
        super().__init__()
        self.slopes = {}

    def record_division(self, path, expr, names):
        # Replay only an already accepted grid expression. Fraction(float)
        # preserves the literal's binary value, including explicit rounding.
        if not any(isinstance(node, ast.Div) for node in ast.walk(expr)):
            return
        slopes = {name: _source_slope(expr, name) for name in names}
        if all(isinstance(slope, Fraction) and slope for slope in slopes.values()):
            self.slopes[path] = slopes


def design_dependencies(fn, caller, declared, *, _all_edges=None, _operand_builders=None):
    """Separate proven formulas, known dependencies and opaque values without evaluation."""
    if not declared:
        return {}
    _, entry = _capture_inputs.get()
    sources = {}

    def is_entry(frame):
        if callable(entry):
            return entry(frame)
        return entry is None or frame.f_code.co_filename == entry

    def source_index(frame):
        return file_index(frame.f_code.co_filename)

    def file_index(filename):
        if filename not in sources:
            try:
                sources[filename] = _source_calls("".join(linecache.getlines(filename)))
            except (SyntaxError, RecursionError):
                sources[filename] = {}, {}, {}, set(), None
        return sources[filename]

    calls, assignments, returns, _, flow = source_index(caller)
    capture = _model_references.get()
    builders = capture.builders if isinstance(capture, _CaptureReferences) else set()
    imported = (capture.cell_scalars(caller, flow) if isinstance(capture, _CaptureReferences)
                and callable(entry) and is_entry(caller) and capture.declared == set(declared) else {})
    wrapper = sys._getframe(1).f_code
    candidates = _calls_at(calls, caller, fn.__name__ if fn else None, sys._getframe(1))
    # Script profiling observes the frontend before the Model decorator returns.
    # Keep exact call identities separate from general selection exemptions.
    if _operand_builders is not None and len(candidates) == 1 and is_entry(caller):
        func = candidates[0].func
        if (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name)
                and func.attr == fn.__name__ and getattr(fn, "_cadflow_recorded", False)):
            _operand_builders.add(candidates[0])
    # A nested helper is a separate consumer, even on the same source line.
    own = flow.call_arguments.get(candidates[0], ()) if fn is not None and len(candidates) == 1 else ()

    def own_or_scalar(line, frame):
        return isinstance(line, ast.Name) and (line in own or type(frame.f_locals.get(line.id)) in (int, float))

    if fn is not None and len(candidates) == 1 and isinstance(capture, _CaptureReferences):
        # A notebook cell has its own filename and line numbers. Match its
        # executed constructor against the expression in the full source.
        if is_entry(caller):
            builders.add(candidates[0] if flow is capture.flow else ast.dump(candidates[0]))
        elif returns.get(caller.f_code.co_firstlineno) is candidates[0]:
            # A single-statement helper returning this exact constructor
            # forwards the recorded result. A selector around it does not.
            outer = caller.f_back
            if outer and is_entry(outer):
                forwarded = _calls_at(source_index(outer)[0], outer, caller.f_code.co_name, caller)
                if len(forwarded) == 1:
                    builders.add(ast.dump(forwarded[0]))
    pattern_call = fn is not None and fn.__name__ in _PATTERNS
    if not candidates and not pattern_call:
        return {"untraced": sorted(declared)}
    refs, direct, scales, affines, combinations = {}, {}, {}, {}, {}
    unknown_paths = set()
    untraced = set(declared) if fn is not None and len(candidates) != 1 else set()

    def argument(frame, name):
        """Return one unambiguous actual expression and the frame it was written in."""
        code, outer = frame.f_code, frame.f_back
        if not outer:
            return None
        flow = source_index(frame)[4]
        calls_at_site = _calls_at(source_index(outer)[0], outer, code.co_name, frame)
        if not flow or len(calls_at_site) != 1:
            return None
        definitions = [d for d in flow.functions.get(code.co_name, ()) if d.lineno == code.co_firstlineno]
        if len(definitions) != 1:
            return None
        definition = definitions[0]
        call = calls_at_site[0]
        if isinstance(call.func, ast.Name):
            target = outer.f_locals.get(call.func.id, outer.f_globals.get(call.func.id))
            bound = type(target) is MethodType
            function = target.__func__ if bound else target
            if type(function) is not FunctionType or function.__code__ is not code:
                return None
        elif isinstance(call.func, ast.Attribute):
            bound = definition in flow.methods
        else:
            return None
        values = _argument_map(definition, call, bound)
        if values is None:
            return None
        if name in values:
            return values[name], outer
        args = definition.args
        defaults = dict(zip(reversed([p.arg for p in (*args.posonlyargs, *args.args)]), reversed(args.defaults)))
        defaults.update((p.arg, default) for p, default in zip(args.kwonlyargs, args.kw_defaults))
        default = defaults.get(name)
        literal = default.operand if isinstance(default, ast.UnaryOp) and isinstance(default.op, (ast.UAdd, ast.USub)) else default
        if isinstance(literal, ast.Constant) and type(literal.value) in (int, float):
            return default, frame
        return None

    def fixed_projection(call, frame):
        if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)
                and isinstance(call.func.value, ast.Name) and call.func.attr in ("cos", "sin")
                and not call.keywords and len(call.args) == 1 and isinstance(call.args[0], ast.Constant)
                and type(call.args[0].value) in (int, float) and abs(call.args[0].value) <= float_info.max):
            return None
        base = call.func.value
        _, writes, _, _, index = source_index(frame)
        if (not module_read(base, frame) or index.imports.get(base.id) != ("cadflow", None)
                or writes.get(("<module>", base.id)) or base.id in index.functions or base.id in index.classes):
            return None
        module = frame.f_globals.get(base.id)
        from ._engine.foundation import expr as engine
        if module is not sys.modules["cadflow"] or getattr(module, call.func.attr, None) is not getattr(engine, call.func.attr):
            return None
        return ast.Constant(getattr(math, call.func.attr)(call.args[0].value))

    def var_factory(func, target):
        cad = sys.modules.get("cadflow")
        return cad and ((isinstance(func, ast.Attribute) and func.attr == "var" and target is cad)
                        or (isinstance(func, ast.Name) and target is not None and target is vars(cad).get("var")))

    def escaped_formal(expr, frame):
        if type(frame.f_locals.get(expr.id)) not in (list, tuple, dict, set):
            return False
        flow = source_index(frame)[4]
        return flow and any(use is not expr for use in flow.escapes.get((frame.f_code.co_name, expr.id), ()))

    def module_read(node, frame):
        # A module initializer reached from a function still reads module names.
        index = source_index(frame)[4]
        return index is not None and index.names.get(node) == ("<module>", node.id)

    def origins(expr, frame, seen, raw_only=False):
        # None denotes missing evidence, distinct from a proven constant.
        if expr is None:
            return [None]
        names = []
        code = frame.f_code
        _, writes, returns, math_reads, index = source_index(frame)

        def trusted_math(base):
            member = index.math_members.get(base)
            if member is None or base.id in declared or sys.modules.get("math") is not math:
                return False
            expected = _MATH_MEMBERS[member]
            binding = math if index.imports[base.id][1] is None else expected
            return frame.f_globals.get(base.id) is binding and vars(math).get(member) is expected

        callees = set()
        for n in ast.walk(expr):
            if isinstance(n, ast.ListComp) and len(n.generators) == 1:
                target = n.generators[0].target
                if isinstance(target, ast.Name):
                    # The iterator is visited separately. Its target belongs
                    # to the comprehension, not the caller's locals/globals.
                    callees.update(v for v in ast.walk(n.elt) if isinstance(v, ast.Name) and v.id == target.id)
            if raw_only and isinstance(n, (ast.IfExp, ast.Compare, ast.BoolOp, ast.Subscript)):
                return [None]
            if raw_only and isinstance(n, ast.Attribute) and n not in callees:
                return [None]
            if isinstance(n, ast.Call):
                func = n.func
                base = func.value if isinstance(func, ast.Attribute) else func
                if not isinstance(base, ast.Name):
                    names.append(None)
                    continue
                local = not module_read(base, frame) and base.id in code.co_varnames + code.co_cellvars + code.co_freevars
                namespace = frame.f_locals if local else frame.f_globals
                target = namespace.get(base.id)
                if not raw_only and trusted_math(base):
                    callees.add(base)
                    continue
                # Arguments have already run. A replacement can restore the
                # original module or callable before we inspect this frame.
                if target is math or base in math_reads:
                    names.append(None)
                    continue
                if var_factory(func, target):
                    if raw_only:
                        callees.add(func)
                        kwargs = {kw.arg: kw.value for kw in n.keywords}
                        label = n.args[0] if n.args else kwargs.get("name")
                        default = n.args[1] if len(n.args) > 1 else kwargs.get("default")
                        if isinstance(label, ast.Constant) and isinstance(default, ast.Name) and label.value == default.id:
                            callees.add(default)
                    callees.add(base)
                    continue
                if raw_only and not (isinstance(func, ast.Name) and func.id in ("range", "enumerate", "tuple", "list")
                                     and not local and func.id not in frame.f_globals):
                    # A conversion such as float(var) can erase a symbolic use.
                    return [None]
                if (isinstance(func, ast.Name) and type(target) is FunctionType
                        and target.__globals__ is frame.f_globals and target.__code__.co_filename == code.co_filename
                        and not target.__code__.co_freevars and target.__code__.co_argcount == 0
                        and not target.__code__.co_kwonlyargcount and not target.__code__.co_varnames):
                    value = returns.get(target.__code__.co_firstlineno)
                    if value is not None and all(isinstance(v, (ast.Name, ast.Load, ast.Constant, ast.BinOp,
                            ast.UnaryOp, ast.operator, ast.unaryop)) for v in ast.walk(value)):
                        # Single-expression helpers can read globals without
                        # exposing them in their argument list. Never invoke them.
                        callees.add(base)
                        if is_entry(frame) and all(ident in declared for ident in target.__code__.co_names):
                            names.extend(origins(value, frame, seen, raw_only))
                        else:
                            names.append(None)
                        continue
                if not (isinstance(func, ast.Name) and func.id in {
                    "range", "enumerate", "zip", "list", "tuple", "dict", "min", "max", "abs",
                    "round", "float", "int", "sum", "len", "sorted", "reversed"
                } and not local and func.id not in frame.f_globals):
                    names.append(None)
                continue
            if not isinstance(n, ast.Name) or not isinstance(n.ctx, ast.Load) or n in callees:
                continue
            at_module = module_read(n, frame)
            binding = index.names.get(n)
            if n in math_reads:
                if not raw_only and trusted_math(n):
                    continue
                names.append(None)
            if binding and isinstance(binding[0], ast.Name):
                if binding not in seen:
                    seen.add(binding)
                    for line, value, _ in writes.get(binding, ()):
                        if value is None and own_or_scalar(line, frame):
                            continue
                        names.extend(origins(value, frame, seen, raw_only))
                continue
            key = (id(frame), at_module, n.id)
            if key in seen:
                continue
            seen.add(key)
            # PEP 709 comprehensions can temporarily materialize globals in
            # f_locals. Only lexical scope identifies a real local binding.
            local = not at_module and (n.id in code.co_varnames or n.id in code.co_cellvars)
            # The first iterable is evaluated outside the comprehension and
            # need not be a free variable in its frame.
            if not at_module and not local and binding:
                index = source_index(frame)[4]
                outer = frame.f_back
                if not outer:
                    names.append(None)
                    continue
                if code.co_name in ("<listcomp>", "<dictcomp>", "<setcomp>"):
                    names.extend(origins(n, outer, seen, raw_only))
                    continue
                if code.co_name == "<genexpr>":
                    # Only an inline consumer proves this generator belongs to
                    # the current activation. A stored iterator can outlive it.
                    consumers = [c for c in _calls_at(source_index(outer)[0], outer, None, frame)
                                 if c.args and isinstance(c.args[0], ast.GeneratorExp)
                                 and c.args[0].lineno == code.co_firstlineno and isinstance(c.func, ast.Name)
                                 and c.func.id in ("next", "tuple", "list", "sum", "min", "max")]
                    if (len(consumers) == 1 and outer.f_code.co_filename == code.co_filename
                            and consumers[0].func.id not in outer.f_globals and consumers[0].func.id not in outer.f_locals):
                        names.extend(origins(n, outer, seen, raw_only))
                    else:
                        names.append(None)
                    continue
                if n.id not in code.co_freevars:
                    names.append(None)
                    continue
                definitions = [d for d in index.functions.get(code.co_name, ()) if d.lineno == code.co_firstlineno]
                parent = index.function_parents.get(definitions[0]) if len(definitions) == 1 else None
                if not isinstance(parent, ast.FunctionDef) or index.writes.get((parent.name, code.co_name)):
                    names.append(None)
                    continue
                # Identical code can have several live closures. A saved callback
                # must not borrow the cells of a later invocation of its factory.
                sites = _calls_at(source_index(outer)[0], outer, code.co_name, frame)
                if len(sites) != 1 or not isinstance(sites[0].func, ast.Name):
                    names.append(None)
                    continue
                target = outer.f_locals.get(sites[0].func.id)
                while outer and not (outer.f_code.co_filename == code.co_filename
                                     and outer.f_code.co_firstlineno == parent.lineno
                                     and n.id in outer.f_code.co_cellvars + outer.f_code.co_freevars):
                    outer = outer.f_back
                if (outer and type(target) is FunctionType and target.__code__ is code
                        and outer.f_locals.get(code.co_name) is target):
                    names.extend(origins(n, outer, seen, raw_only))
                else:
                    names.append(None)
                continue
            if not local and n.id in declared and n.id in frame.f_globals and is_entry(frame):
                names.append(n.id)
                if len(writes.get(("<module>", n.id), ())) <= 1:
                    continue
            if frame is caller and at_module and n.id in imported:
                names.extend(imported[n.id][1])
                continue
            scope = code.co_name if local else "<module>"
            definitions = writes.get((scope, n.id), ())
            # Include later writes too. A loop-carried assignment can affect
            # the next invocation of exactly the same source line.
            for line, value, _ in definitions:
                if value is None and (line is n or own_or_scalar(line, frame)):
                    continue
                names.extend(origins(value, frame, seen, raw_only))
            arguments = code.co_varnames[:code.co_argcount + code.co_kwonlyargcount]
            if local and n.id in arguments:
                if escaped_formal(n, frame):
                    names.append(None)
                actual = argument(frame, n.id)
                names.extend(origins(*actual, seen, raw_only) if actual else [None])
            elif not definitions and (local or n.id in frame.f_globals or n.id not in vars(builtins)):
                names.append(None)
        return names

    if fn is None:
        # Internal library operations may derive several nodes from one
        # public call. Only its arguments are evidence, never a path mapping.
        from .frontend import Shape

        for call in candidates:
            for arg in [*call.args, *(kw.value for kw in call.keywords)]:
                if isinstance(arg, ast.Name) and isinstance(caller.f_locals.get(arg.id), Shape):
                    continue
                names = origins(arg, caller, set())
                untraced.update(declared if None in names else names)
        return {"untraced": sorted(untraced)} if untraced else {}

    surface_call = fn.__name__ in _POLE_SURFACES
    shared_calls = set()

    def in_loop(loop, frame):
        return loop.body[0].lineno <= frame.f_lineno <= loop.body[-1].end_lineno

    def alias(expr, frame=caller):
        seen = set()
        _, writes_by_name, _, math_reads, index = source_index(frame)
        while isinstance(expr, ast.Name) and expr.id not in declared and expr.id not in seen:
            if expr in math_reads or isinstance(index.names.get(expr, (None,))[0], ast.Name):
                break
            seen.add(expr.id)
            code = frame.f_code
            at_module = module_read(expr, frame)
            if not at_module and (expr.id in code.co_freevars or expr.id in code.co_varnames[:code.co_argcount + code.co_kwonlyargcount]):
                break
            scope = code.co_name if not at_module and expr.id in code.co_varnames + code.co_cellvars else "<module>"
            writes = [w for w in writes_by_name.get((scope, expr.id), ()) if w[1] is not None or w[0] is not expr]
            if len(writes) != 1:
                break
            line, value, simple = writes[0]
            if isinstance(simple, ast.For):
                # The assignment dominates later uses in this iteration only.
                # For ordinary dimensions require an unconditional scalar assignment.
                # A context manager could suppress a failed write from this iteration.
                scalar = (type(frame.f_locals.get(expr.id)) in (int, float)
                          and any(getattr(stmt, "value", None) is value for stmt in simple.body))
                simple = (surface_call or scalar) and in_loop(simple, frame) and expr.lineno <= simple.body[-1].end_lineno
            # A stored generator may already have yielded part of its sequence.
            if not simple or line >= expr.lineno or value is None or isinstance(value, ast.GeneratorExp):
                break
            if surface_call and value in index.shared_values:
                shared_calls.update(n for n in ast.walk(value) if isinstance(n, ast.Call))
            expr = value
        return expr

    def resolve(expr, frame):
        """Follow immutable aliases and supplied arguments in their defining frames."""
        expr = alias(expr, frame)
        while isinstance(expr, ast.Name):
            code = frame.f_code
            if isinstance(source_index(frame)[4].names.get(expr, (None,))[0], ast.Name):
                break
            if (module_read(expr, frame) or expr.id not in code.co_varnames[:code.co_argcount + code.co_kwonlyargcount]
                    or source_index(frame)[1].get((code.co_name, expr.id)) or escaped_formal(expr, frame)):
                break
            actual = argument(frame, expr.id)
            if actual is None:
                break
            expr, frame = actual
            expr = alias(expr, frame)
        return expr, frame

    loop_zero = ast.Constant(value=0)
    zero_product = ast.Constant(value=0)

    def arithmetic(expr, frame):
        """Substitute only proven immutable bindings into a fresh arithmetic tree."""
        expr, frame = resolve(expr, frame)
        if isinstance(expr, ast.Constant):
            return expr
        if isinstance(expr, ast.Call):
            base = expr.func.value if isinstance(expr.func, ast.Attribute) else expr.func
            target = frame.f_locals.get(base.id, frame.f_globals.get(base.id)) if isinstance(base, ast.Name) else None
            if var_factory(expr.func, target):
                # An explicit Var may wrap the same declared script input. Its
                # symbolic tree supplies the canonical coefficients at export.
                keywords = {kw.arg: kw.value for kw in expr.keywords}
                name = expr.args[0] if expr.args else keywords.get("name")
                value = expr.args[1] if len(expr.args) > 1 else keywords.get("default")
                if isinstance(name, ast.Constant) and isinstance(value, ast.Name) and name.value == value.id:
                    return arithmetic(value, frame)
        if isinstance(expr, ast.Name):
            code = frame.f_code
            _, writes, _, _, index = source_index(frame)
            if isinstance(index.names.get(expr, (None,))[0], ast.Name):
                return None
            if frame is caller and module_read(expr, frame) and expr.id in imported:
                return imported[expr.id][0]
            if expr.id not in declared and expr in index.loop_coefficients:
                loop, key, choices = index.loop_coefficients[expr]
                if isinstance(choices, range) and (
                        "range" in frame.f_locals or "range" in frame.f_globals or frame.f_builtins.get("range") is not range):
                    return None
                definitions = writes.get(key, ())
                if (key[0] == code.co_name and len(definitions) == 1 and in_loop(loop, frame)
                        and (definitions[0][1] is loop.iter or index.loop_bounds.get(definitions[0][1]) is loop)
                        and (code.co_name == "<module>" or expr.id in code.co_varnames)):
                    current = frame.f_locals.get(expr.id)
                    if type(current) is int and current in choices:
                        return loop_zero if current == 0 else ast.Constant(value=current)
            if (expr.id in declared and (module_read(expr, frame) or expr.id not in code.co_varnames + code.co_freevars + code.co_cellvars)
                    and is_entry(frame) and len(writes.get(("<module>", expr.id), ())) <= 1):
                return expr
        if isinstance(expr, ast.UnaryOp):
            operand = arithmetic(expr.operand, frame)
            if operand is not None:
                return ast.UnaryOp(op=expr.op, operand=operand)
        if isinstance(expr, ast.BinOp):
            if isinstance(expr.op, ast.Pow):
                # Check the original operands before alias or loop substitution.
                # Literal ** cannot dispatch to a replaced math module member.
                # A float exponent also avoids unbounded integer exponentiation.
                if not (isinstance(expr.left, ast.Constant) and isinstance(expr.right, ast.Constant)
                        and type(expr.left.value) in (int, float) and 0 < expr.left.value <= float_info.max
                        and type(expr.right.value) is float and isfinite(expr.right.value)):
                    return None
                try:
                    factor = expr.left.value ** expr.right.value
                except OverflowError:
                    return None
                return ast.Constant(value=factor) if factor and isfinite(factor) else None
            left, right = arithmetic(expr.left, frame), arithmetic(expr.right, frame)
            if left is not None and right is not None:
                # Only a proven iteration zero times a single driver is inert.
                # Keep cancellations and sampled zeros in the expression.
                if isinstance(expr.op, ast.Mult) and (
                        left is loop_zero and isinstance(right, ast.Name)
                        or right is loop_zero and isinstance(left, ast.Name)):
                    return zero_product
                return ast.BinOp(left=left, op=expr.op, right=right)
        return None

    active_helpers = {}
    grid_limit = 262144
    remaining_grid_steps = grid_limit

    @lru_cache(maxsize=None)
    def expanded_size(node):
        # Count every occurrence but visit shared subtrees only once. Reject
        # oversized scalars even when hidden inside a row or helper argument.
        size = 1 + sum(expanded_size(child) for child in ast.iter_child_nodes(node))
        return size if isinstance(node, ast.Tuple) or size <= 4096 else grid_limit + 1

    @lru_cache(maxsize=None)
    def cell_inputs(definition, filename, caller_filename):
        """A cell's formal inputs become module reads when the cell body runs separately."""
        notebook = capture.flow
        name = definition.name
        saved = notebook.functions.get(name, ())
        if (len(saved) != 1 or saved[0] not in notebook.cell_helpers
                or notebook.cell_writes.get(name) or ast.dump(saved[0]) != ast.dump(definition)):
            return set()
        # Explicit arguments and hidden reads can share the same input. Neither
        # is proof if a cell rebound it or exposed the module namespace.
        keys = notebook.cell_helpers[saved[0]] & capture.declared
        if not keys or any(key not in declared or len(notebook.cell_writes.get(key, ())) != 1 for key in keys):
            return set()
        for index in (notebook, file_index(filename)[4], file_index(caller_filename)[4]):
            if "*" in index.imports or keys.intersection(index.functions):
                return set()
            if any(index.writes.get(("<module>", key)) or key in index.imports or key in index.classes
                   for key in keys | {name}):
                return set()
            if any(scope == "<module>" and key in {"globals", "locals", "vars", "exec", "eval"}
                   for scope, key in index.names.values()):
                return set()
        return keys

    def grid_helper(call, frame, indices, helper):
        """Expand only direct calls, with a fresh lexical environment per invocation."""
        name = call.func.id
        code = frame.f_code if helper is None else helper.__code__
        _, writes, _, _, index = file_index(code.co_filename)
        if name in indices or call in shared_calls or name in index.imports or name in vars(builtins):
            return None
        if name in code.co_freevars:
            # Only a sibling definition in the live caller can supply a
            # captured function. Never resolve a closure by spelling alone.
            if helper is None or name not in frame.f_code.co_cellvars:
                return None
            target = frame.f_locals.get(name)
            if (type(target) is not FunctionType or source_index(frame)[1].get((frame.f_code.co_name, name))
                    or helper.__closure__[code.co_freevars.index(name)].cell_contents is not target):
                return None
        elif name in code.co_varnames + code.co_cellvars:
            if helper is not None or writes.get((code.co_name, name)):
                return None
            target = frame.f_locals.get(name)
        else:
            if writes.get(("<module>", name)):
                return None
            target = frame.f_globals.get(name)
        if (type(target) is not FunctionType or target.__code__.co_name != name
                or target.__globals__ is not frame.f_globals or target in active_helpers):
            return None
        filename = target.__code__.co_filename
        if filename != code.co_filename and not (
                isinstance(capture, _CaptureReferences) and capture.flow
                and name in capture.flow.functions and is_entry(frame)):
            return None
        _, _, _, _, source = file_index(filename)
        line = target.__code__.co_firstlineno
        definitions = source.functions.get(name, ()) if source else ()
        if len(definitions) != 1 or definitions[0].lineno != line:
            return None
        definition = definitions[0]
        if not isinstance(definition, ast.FunctionDef) or definition.decorator_list:
            return None
        body = definition.body[1:] if ast.get_docstring(definition, clean=False) is not None else definition.body
        if not body or not isinstance(body[-1], ast.Return):
            return None
        if filename != code.co_filename:
            # Only accept another cell if the full notebook confirms its source.
            cells = capture.flow.functions.get(name, ())
            if len(cells) != 1 or ast.dump(cells[0]) != ast.dump(definition):
                return None
        values = _argument_map(definition, call, False)
        args = definition.args
        if values is None or values.keys() != {p.arg for p in (*args.posonlyargs, *args.args, *args.kwonlyargs)}:
            return None
        bindings = {}
        for formal, actual in values.items():
            context = indices
            if helper is None and isinstance(actual, ast.Name) and actual.id not in indices:
                fixed, owner = resolve(actual, frame)
                if isinstance(fixed, ast.Constant) or (owner is frame and isinstance(fixed, (ast.Tuple, ast.List))):
                    actual, context = fixed, {}
            value = grid_expression(actual, frame, context, helper)
            if value is None:
                return None
            bindings[formal] = value
        # Keep the single-return index used by constructor forwarding and
        # scalar origin detection unchanged. Check even unused initializers.
        inputs = set()
        if (entry is not None and isinstance(capture, _CaptureReferences) and capture.flow
                and frame.f_code.co_name == "<module>" and frame.f_locals is frame.f_globals and is_entry(frame)):
            inputs = cell_inputs(definition, filename, frame.f_code.co_filename).intersection(frame.f_globals)
        active_helpers[target] = inputs
        try:
            for statement in body[:-1]:
                if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
                    local = statement.targets[0]
                elif isinstance(statement, ast.AnnAssign):
                    local = statement.target
                else:
                    return None
                if not isinstance(local, ast.Name) or local.id in bindings or isinstance(statement.value, ast.Name):
                    return None
                value = grid_expression(statement.value, frame, bindings, target)
                if value is None or (isinstance(statement.value, ast.Subscript) and isinstance(value, ast.Tuple)):
                    return None
                # Reusing a local in both operands builds a DAG. Bound its
                # expanded cost before the per-coordinate tree walks.
                if expanded_size(value) > grid_limit:
                    return None
                bindings[local.id] = value
            result = body[-1].value
            if isinstance(result, ast.Name):
                if result.id in values:
                    return None
            elif not isinstance(result, (ast.Tuple, ast.List, ast.ListComp, ast.Call, ast.IfExp)):
                return None
            expanded = grid_expression(result, frame, bindings, target)
            if expanded is not None and (isinstance(expanded, ast.Tuple) or isinstance(result, ast.IfExp)):
                return expanded if expanded_size(expanded) <= grid_limit else None
        finally:
            del active_helpers[target]

    def bind_target(target, item, bindings):
        """Unpack already expanded values without resolving them in the new scope."""
        nonlocal remaining_grid_steps
        if isinstance(target, ast.Name):
            bindings[target.id] = item
            return True
        if (not isinstance(target, (ast.Tuple, ast.List)) or not isinstance(item, (ast.Tuple, ast.List))
                or len(target.elts) != len(item.elts)):
            return False
        remaining_grid_steps -= len(target.elts)
        return remaining_grid_steps >= 0 and all(
            bind_target(part, value, bindings) for part, value in zip(target.elts, item.elts))

    def signed_integer(node):
        # Python parses a signed integer literal as a unary operation.
        sign = 1
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            sign = -1 if isinstance(node.op, ast.USub) else 1
            node = node.operand
        if isinstance(node, ast.Constant) and type(node.value) is int:
            return sign * node.value

    # Expanded lists, ranges and slices also use ast.Tuple internally. Only
    # actual tuples have Python's tuple comparison semantics.
    index_tuples = set()

    def tuple_value(items):
        value = ast.Tuple(elts=items)
        index_tuples.add(value)
        return value

    def fixed_index(node, indices, frame):
        if isinstance(node, ast.Name):
            if indices is not None and node.id in indices:
                node = indices[node.id]
                if isinstance(node, ast.Tuple) and node not in index_tuples:
                    return None
            elif frame is not None:
                node, _ = resolve(node, frame)
            # Arguments and aliases belong to their defining scope. Never
            # rebind names inside them to a receiving helper's indices.
            indices = frame = None
        if isinstance(node, ast.Tuple):
            values = tuple(fixed_index(item, indices, frame) for item in node.elts)
            return values if all(type(x) is int for x in values) else None
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = fixed_index(node.operand, indices, frame)
            if type(value) is int:
                return -value if isinstance(node.op, ast.USub) else value
            return None
        return signed_integer(node)

    comparisons = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt,
                   ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge}

    def fixed_condition(test, indices, frame):
        if isinstance(test, ast.BoolOp):
            values = [fixed_condition(item, indices, frame) for item in test.values]
            if None not in values:
                return all(values) if isinstance(test.op, ast.And) else any(values)
        if isinstance(test, ast.Compare):
            left = fixed_index(test.left, indices, frame)
            result = True
            for op, item in zip(test.ops, test.comparators):
                compare = comparisons.get(type(op))
                right = fixed_index(item, indices, frame)
                if compare is None or left is None or type(left) is not type(right):
                    return None
                result &= compare(left, right)
                left = right
            return result

    def grid_expression(expr, frame, indices, helper=None, *, consume=False):
        """Expand fixed iterations in source order. Never run user expressions or match pole values."""
        nonlocal remaining_grid_steps
        remaining_grid_steps -= 1
        if remaining_grid_steps < 0:
            return None

        def builtin(call, names, *, keywords=False):
            if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
                    and call.func.id in names and (keywords or not call.keywords) and call.func.id not in indices):
                return False
            name = call.func.id
            # A shadowing local may have been deleted after building the grid.
            code = helper.__code__ if helper is not None else frame.f_code
            if (name in code.co_freevars + code.co_varnames + code.co_cellvars
                    or file_index(code.co_filename)[1].get(("<module>", name))):
                return False
            if helper is not None:
                return name not in helper.__globals__ and helper.__builtins__.get(name) is vars(builtins)[name]
            return (name not in frame.f_locals and name not in frame.f_globals
                    and frame.f_builtins.get(name) is vars(builtins)[name])

        def sequence(node):
            nonlocal remaining_grid_steps
            if isinstance(node, ast.Name) and node.id not in indices:
                if helper is not None:
                    return None
                # The initializer was evaluated outside the comprehension.
                # Its free names must not bind to a same-named loop target.
                value = grid_expression(alias(node, frame), frame, {})
                return value.elts if isinstance(value, (ast.List, ast.Tuple)) else None
            if builtin(node, ("range",)) and 1 <= len(node.args) <= 3:
                args = [signed_integer(bound(arg)) for arg in node.args]
                if None in args or (len(args) == 3 and args[2] == 0):
                    return None
                values = range(*args)
                if values[min(65536, remaining_grid_steps):]:
                    return None
                remaining_grid_steps -= len(values)
                return [ast.Constant(value=i) for i in values]
            if builtin(node, ("enumerate",), keywords=True):
                if len(node.args) == 2 and not node.keywords:
                    start = bound(node.args[1])
                elif len(node.args) == 1 and len(node.keywords) == 1 and node.keywords[0].arg == "start":
                    start = bound(node.keywords[0].value)
                elif len(node.args) == 1 and not node.keywords:
                    start = ast.Constant(value=0)
                else:
                    return None
                start = signed_integer(start)
                if start is None:
                    return None
                items = sequence(node.args[0])
                if items is None:
                    return None
                remaining_grid_steps -= len(items)
                if remaining_grid_steps < 0:
                    return None
                return [tuple_value([ast.Constant(value=i), item]) for i, item in enumerate(items, start)]
            if builtin(node, ("zip",), keywords=True):
                # Only consume a fresh iterator here. A stored zip may have
                # already yielded rows, so it is never a reusable binding.
                strict = False
                if node.keywords:
                    option = node.keywords[0]
                    if (len(node.keywords) != 1 or option.arg != "strict"
                            or not isinstance(option.value, ast.Constant) or type(option.value.value) is not bool):
                        return None
                    strict = option.value.value
                args = node.args
                transpose = len(args) == 1 and isinstance(args[0], ast.Starred)
                if transpose:
                    # The rows are already expanded in their defining scope.
                    # Never resolve a leftover name against a loop variable here.
                    args = sequence(args[0].value)
                    if args is None or len(args) > remaining_grid_steps:
                        return None
                    remaining_grid_steps -= len(args)
                columns = []
                for arg in args:
                    if transpose:
                        if not isinstance(arg, (ast.Tuple, ast.List)):
                            return None
                        items = arg.elts
                    else:
                        items = sequence(arg)
                    if items is None or (strict and columns and len(items) != len(columns[0])):
                        return None
                    remaining_grid_steps -= len(items)
                    if remaining_grid_steps < 0:
                        return None
                    columns.append(items)
                return [tuple_value(list(row)) for row in zip(*columns)]
            result = grid_expression(node, frame, indices, helper, consume=True)
            if isinstance(result, (ast.List, ast.Tuple)):
                return result.elts

        def bound(arg):
            if isinstance(arg, ast.Name) and arg.id in indices:
                return indices[arg.id]
            if helper is not None:
                return arg
            arg, owner = resolve(arg, frame)
            if not isinstance(arg, ast.Name) or arg.id in declared or arg.id in indices:
                return arg
            code = owner.f_code
            scope = code.co_name if arg.id in code.co_varnames + code.co_cellvars else "<module>"
            _, writes, _, _, flow = source_index(owner)
            definitions = writes.get((scope, arg.id), ())
            if len(definitions) == 1:
                values = definitions[0][1]
                loop = flow.loop_bounds.get(values)
                if loop is not None and in_loop(loop, owner):
                    current = (owner.f_globals if scope == "<module>" else owner.f_locals).get(arg.id)
                    if type(current) in (int, bool) and all(type(item.value) is type(current) for item in values.elts):
                        return ast.Constant(value=current)
            return arg

        if isinstance(expr, ast.Name):
            if helper is None or expr.id in indices:
                return indices.get(expr.id, expr)
            if expr.id in active_helpers[helper]:
                source = file_index(helper.__code__.co_filename)[4]
                if source.names.get(expr) == ("<module>", expr.id):
                    return expr
            return None
        if isinstance(expr, ast.Constant):
            return expr
        if isinstance(expr, ast.IfExp):
            test = bound(expr.test)
            if isinstance(test, ast.Constant) and type(test.value) is bool:
                choice = test.value
            else:
                choice = fixed_condition(expr.test, indices, frame if helper is None else None)
            if choice is not None:
                return grid_expression(expr.body if choice else expr.orelse, frame, indices, helper)
            return None
        if builtin(expr, ("tuple", "list")) and len(expr.args) == 1:
            items = sequence(expr.args[0])
            if items is not None:
                return tuple_value(items) if expr.func.id == "tuple" else ast.Tuple(elts=items)
            return None
        if helper is not None and builtin(expr, ("range",)) and 1 <= len(expr.args) <= 3:
            items = sequence(expr)
            return ast.Tuple(elts=items) if items is not None else None
        if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name):
            return grid_helper(expr, frame, indices, helper)
        # A generator stored in an argument or local container is single-use.
        # Expand it only when an enclosing operation consumes it immediately.
        if isinstance(expr, ast.GeneratorExp) and not consume:
            return None
        if isinstance(expr, (ast.ListComp, ast.GeneratorExp)) and len(expr.generators) == 1:
            loop = expr.generators[0]
            if loop.is_async or loop.ifs:
                return None
            items = sequence(loop.iter)
            if items is None:
                return None
            result = []
            for item in items:
                nested = indices.copy()
                if not bind_target(loop.target, item, nested):
                    return None
                pole = grid_expression(expr.elt, frame, nested, helper)
                if pole is None:
                    return None
                result.append(pole)
            return ast.Tuple(elts=result)
        if isinstance(expr, (ast.List, ast.Tuple)):
            items = [grid_expression(item, frame, indices, helper) for item in expr.elts]
            if None not in items:
                return tuple_value(items) if isinstance(expr, ast.Tuple) else ast.Tuple(elts=items)
            return None
        if isinstance(expr, ast.Subscript):
            if isinstance(expr.slice, ast.Slice):
                # Only literal bounds may reorder the proven source expressions.
                parts = []
                for part in (expr.slice.lower, expr.slice.upper, expr.slice.step):
                    value = signed_integer(part)
                    if part is not None and value is None:
                        return None
                    parts.append(value)
                if parts[2] == 0:
                    return None
                items = sequence(expr.value)
                if items is None:
                    return None
                selected = items[slice(*parts)]
                remaining_grid_steps -= len(selected)
                return ast.Tuple(elts=selected) if remaining_grid_steps >= 0 else None
            index = signed_integer(grid_expression(expr.slice, frame, indices, helper))
            items = sequence(expr.value)
            if items is not None and index is not None and -len(items) <= index < len(items):
                return items[index]
        if isinstance(expr, ast.UnaryOp):
            if helper is not None and not isinstance(expr.op, (ast.UAdd, ast.USub)):
                return None
            operand = grid_expression(expr.operand, frame, indices, helper)
            if operand is not None:
                return ast.UnaryOp(op=expr.op, operand=operand)
        if isinstance(expr, ast.BinOp):
            if helper is not None and not isinstance(expr.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
                return None
            left = grid_expression(expr.left, frame, indices, helper)
            right = grid_expression(expr.right, frame, indices, helper)
            if left is not None and right is not None:
                return ast.BinOp(left=left, op=expr.op, right=right)
        return None


    def operand_selectors(operands, frame):
        def unresolved(expr):
            if isinstance(expr, ast.Name):
                code = frame.f_code
                # A closed-over shape belongs to its enclosing function. Its
                # model instance need not be a free variable of this helper.
                if expr.id in code.co_freevars:
                    owner = frame.f_back
                    while owner and owner.f_code.co_filename == code.co_filename:
                        if expr.id in owner.f_code.co_cellvars:
                            definitions = index.functions.get(owner.f_code.co_name, ())
                            writes = [v for d in definitions if d.lineno == owner.f_code.co_firstlineno
                                      for v in index.writes.get((d, expr.id), ())]
                            if writes:
                                return operand_selectors(writes, owner)
                            break
                        owner = owner.f_back
                if expr.id in code.co_varnames[:code.co_argcount + code.co_kwonlyargcount]:
                    actual = argument(frame, expr.id)
                    if actual:
                        return operand_selectors([actual[0]], actual[1])
                # Notebook cells exchange shapes through function arguments.
                # Resolve an earlier cell against the full notebook, using
                # only builders actually observed by the capture.
                if (code.co_name == "<module>" and isinstance(capture, _CaptureReferences)
                        and capture.flow and is_entry(frame)):
                    writes = capture.flow.cell_writes.get(expr.id)
                    if writes:
                        return _selection_inputs(capture.flow, writes, declared, namespace, builders)
            return origins(expr, frame, set())

        index = source_index(frame)[4]
        if index is None:
            return set(declared)
        namespace = {**frame.f_globals, **frame.f_locals}
        # Helpers can call a sibling function whose own closed-over builders
        # are absent from the caller's locals.
        for fn_name in index.functions:
            helper = namespace.get(fn_name)
            if type(helper) is FunctionType and helper.__closure__ and helper.__code__.co_filename == frame.f_code.co_filename:
                for key, cell in zip(helper.__code__.co_freevars, helper.__closure__):
                    if key not in namespace:
                        try:
                            namespace[key] = cell.cell_contents
                        except ValueError:
                            continue  # Empty closure cell
        return _selection_inputs(index, operands, declared, namespace,
                                 builders, operand_builders=_operand_builders or (), unresolved=unresolved, wrapper=wrapper)

    grid_checks, symbolic_inputs, projections = _GridChecks(), {}, set()
    shared_rows = {}

    def unpacked_scalar(read):
        loop, scope, conflicts = flow.unpacked_reads[read]
        targets, rows = loop.target.elts, loop.iter.elts
        code = caller.f_code
        if isinstance(scope, ast.Module):
            if code.co_name != "<module>" or caller.f_locals is not caller.f_globals:
                return read
        elif not isinstance(scope, ast.FunctionDef) or code.co_firstlineno != scope.lineno or code.co_name != scope.name:
            return read
        if not is_entry(caller):
            return read
        tags = []
        column = None
        for i, target in enumerate(targets):
            name = target.id
            if name in declared or (code.co_name != "<module>" and name not in code.co_varnames):
                return read
            writes = assignments.get((code.co_name, name), ())
            # A mutable iterator adds an escape marker (AST read, None, False)
            # for the operation itself. Every other write or escape vetoes it.
            if (not writes or writes[0][0] != target.lineno
                    or len(writes) > 1 and writes[1:] != [(read, None, False)]):
                return read
            values = writes[0][1]
            if flow.loop_bounds.get(values) is loop:
                if name == read.id or not all(type(v.value) in (int, bool, str)
                        or type(v.value) is float and isfinite(v.value) for v in values.elts):
                    return read
                tags.append((caller.f_locals.get(name), values.elts))
                continue
            if name == read.id and values is loop.iter:
                column = i
            for row in rows:
                item = row.elts[i]
                if _linear(item) is None:
                    return read
                for n in ast.walk(item):
                    if isinstance(n, ast.Name) and (n.id not in declared or n.id in conflicts or not module_read(n, caller)
                            or not (type(driver := caller.f_globals.get(n.id)) is int
                                    or type(driver) is float and isfinite(driver))
                            or len(assignments.get(("<module>", n.id), ())) > 1):
                        return read
        if column is None or not tags:
            return read
        matches = [r for j, r in enumerate(rows) if all(type(value) is type(values[j].value) and value == values[j].value
                                                        for value, values in tags)]
        return matches[0].elts[column] if len(matches) == 1 else read

    def visit(path, expr, frame=caller):
        if frame is caller and len(candidates) == 1 and expr in flow.unpacked_reads and expr in own:
            expr = unpacked_scalar(expr)
        original = expr
        if (frame is caller and surface_call and len(candidates) == 1 and expr in flow.row_reads
                and path.startswith("points.") and path.count(".") == 1):
            row, sites = flow.row_reads[expr]
            if candidates[0] in sites:
                shared_rows[expr.id] = sites
                expr = row
        expr, owner = resolve(expr, frame)
        grid = len(candidates) == 1 and surface_call and path.split(".")[0] in ("points", "control_points", "weights")
        if grid and not isinstance(expr, (ast.List, ast.Tuple, ast.Name, ast.Constant)):
            expanded = grid_expression(expr, owner, {}, consume=True)
            if expanded is not None:
                original = expr = expanded
                frame = owner
        if isinstance(expr, (ast.List, ast.Tuple)) and not any(isinstance(item, ast.Starred) for item in expr.elts):
            if grid:
                grid_checks[path] = len(expr.elts)
            for i, item in enumerate(expr.elts):
                # Workplane.extrude records local coordinates as Model.extrude's x/y/z.
                if fn.__name__ == "extrude" and path == "vector" and len(expr.elts) == 3:
                    visit("xyz"[i], item, owner)
                else:
                    visit(f"{path}.{i}", item, owner)
            return
        # Only reduce a literal projection in a weight product or quotient.
        # Leave every other operand intact for the normal dependency analysis.
        if (grid and path.startswith("weights.") and isinstance(original, ast.BinOp)
                and isinstance(original.op, (ast.Mult, ast.Div))):
            operand, call = original.left, original.right
            factor = fixed_projection(call, frame)
            if factor is None and isinstance(original.op, ast.Mult):
                operand, factor = call, fixed_projection(operand, frame)
            if factor is not None:
                original = expr = ast.BinOp(left=operand, op=original.op, right=factor)
                owner = frame
                projections.add(path)
        names = origins(original, frame, set())
        if None in names:
            unknown_paths.add(path)
            names = [n for n in names if n is not None]
        if grid and path not in unknown_paths:
            resolved = arithmetic(expr, owner)
            linear = _linear(resolved, prune_zero=True) if resolved is not None else None
            if linear is not None:
                grid_checks[path] = linear
                names = [name for name in names if name in linear[0]]
        if not names:
            return
        if path == "vector" and fn.__name__ == "extrude":
            untraced.update(names)
            return
        refs[path] = list(dict.fromkeys([*refs.get(path, ()), *names]))
        if len(candidates) != 1 or path in unknown_paths:
            return
        expr = resolved if grid else arithmetic(expr, owner)
        if expr is None:
            if grid and path.count(".") < 3:
                raw = origins(original, frame, set(), raw_only=True)
                if not raw:
                    symbolic_inputs[path] = refs[path]
            return
        if not grid:
            linear = _linear(expr)
            if linear is not None and zero_product in ast.walk(expr):
                refs[path] = [name for name in refs[path] if name in linear[0]]
                if not refs[path]:
                    refs.pop(path)
                    return
        if len(refs[path]) > 1 or (pattern_call and path == "spacing"):
            if pattern_call and path == "spacing" and isinstance(expr, ast.Name) and refs[path] == [expr.id]:
                direct[path] = expr.id
            if len(refs[path]) <= 16 and linear is not None:
                combinations[path] = linear
                if grid and not path.startswith("weights.") and linear[0].keys() == set(refs[path]):
                    grid_checks.record_division(path, expr, refs[path])
            return
        name = refs[path][0]
        if isinstance(expr, ast.Name) and expr.id == name:
            direct[path] = name
            return
        if isinstance(expr, ast.BinOp) and isinstance(expr.op, (ast.Mult, ast.Div)):
            left, right = expr.left, expr.right
            if isinstance(expr.op, ast.Mult) and isinstance(left, ast.Constant):
                left, right = right, left
            if (isinstance(left, ast.Name) and left.id == name and isinstance(right, ast.Constant)
                    and type(right.value) in (int, float)):
                if right.value == 0:
                    if isinstance(expr.op, ast.Mult):
                        refs.pop(path)
                    return
                scales[path] = dict(parameter=name, constant=right.value,
                                    op="divide" if isinstance(expr.op, ast.Div) else "multiply")
                return
        if grid and path.startswith("weights."):
            linear = _linear(expr, scale_only=True)
        if (not grid and isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Sub)
                and all(isinstance(x, ast.Name) and x.id == name for x in (expr.left, expr.right))):
            refs.pop(path)
        elif linear is not None and linear[0].keys() == {name} and linear[0][name] != 0:
            affines[path] = linear[0][name], linear[1]
            if grid and not path.startswith("weights."):
                grid_checks.record_division(path, expr, refs[path])

    def same_edge_source(call, shape, model):
        from .frontend import Model, Shape

        if (not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute) or call.func.attr != "edges"
                or not isinstance(call.func.value, ast.Name) or len(call.args) != 1 or call.keywords
                or not isinstance(call.args[0], ast.Name) or flow.names[call.args[0]] != flow.names[shape]):
            return False
        receiver = call.func.value
        namespace = {**caller.f_globals, **caller.f_locals}
        if (namespace.get(receiver.id) is not model or type(namespace.get(shape.id)) is not Shape
                or getattr_static(model, "edges", None) is not Model.edges):
            return False
        for name in (receiver, shape):
            binding = flow.names[name]
            writes = assignments.get(binding, ())
            formals = caller.f_code.co_varnames[:caller.f_code.co_argcount + caller.f_code.co_kwonlyargcount]
            if name.id in declared or name.id in caller.f_code.co_freevars:
                return False
            if name.id in formals:
                if writes:
                    return False
            elif (len(writes) != 1 or not isinstance(writes[0][0], int) or writes[0][0] >= call.lineno
                  or (name is shape and writes[0][2] is not True)):
                return False
        return True

    def edge_inputs(read, shape):
        """Bound a selector's free inputs without executing its predicates or callbacks."""
        from .frontend import Model, Shape

        query = flow.edge_queries.get(read) if isinstance(read, ast.Name) else None
        model = getattr(fn, "__self__", None)
        if query is None or type(model) is not Model or not isinstance(shape, ast.Name) or not is_entry(caller):
            return

        def builtin(name):
            return (name not in caller.f_globals and name not in caller.f_locals and not assignments.get(("<module>", name))
                    and caller.f_builtins.get(name) is vars(builtins)[name])

        if not builtin("len") or not builtin("enumerate"):
            return
        # Check calls throughout the source, including helper bodies. Opaque
        # factories and methods may have changed the edge implementation
        # between enumeration and the finish, even without a visible Store.
        namespace = {**caller.f_globals, **caller.f_locals}
        for sites in calls.values():
            for _, site in sites:
                target = site.func
                if isinstance(target, ast.Name):
                    if target.id in flow.functions or target in flow.math_members:
                        continue
                    if target.id in ("abs", "all", "any", "enumerate", "float", "int", "len", "list", "max",
                                     "min", "print", "range", "round", "sum", "tuple", "zip") and builtin(target.id):
                        continue
                if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name):
                    owner = namespace.get(target.value.id)
                    if target.value in flow.math_members or owner is sys.modules["cadflow"] and target.attr == "Model":
                        continue
                    if owner is model and type(getattr_static(Model, target.attr, None)) is FunctionType:
                        continue
                    if target.attr in ("validate", "export_step") and type(getattr_static(Shape, target.attr)) is FunctionType:
                        continue
                return
        bound = set()
        drivers = set()
        edge = None
        if isinstance(query, ast.ListComp):
            if len(query.generators) != 1:
                return
            gen, = query.generators
            enum = gen.iter
            if (gen.is_async or not isinstance(gen.target, ast.Tuple) or len(gen.target.elts) != 2
                    or not all(isinstance(v, ast.Name) for v in gen.target.elts)
                    or not isinstance(enum, ast.Call) or not isinstance(enum.func, ast.Name)
                    or enum.func.id != "enumerate" or len(enum.args) != 1 or enum.keywords
                    or not same_edge_source(alias(enum.args[0]), shape, model)):
                return
            index, edge = gen.target.elts
            if flow.names.get(query.elt) != (index, index.id) or index.id == edge.id:
                return
            bound.update(((index, index.id), (edge, edge.id)))
        elif caller.f_code.co_name != "<module>":
            return

        def callback(target):
            if isinstance(target, ast.Lambda):
                definition, body, scope = target, [target.body], "<lambda>"
            elif isinstance(target, ast.Name) and flow.names[target] == ("<module>", target.id):
                defs = flow.functions.get(target.id, ())
                obj = caller.f_globals.get(target.id)
                if (len(defs) != 1 or assignments.get(flow.names[target]) or type(obj) is not FunctionType
                        or obj.__globals__ is not caller.f_globals or obj.__code__.co_freevars
                        or obj.__code__.co_filename != caller.f_code.co_filename
                        or obj.__code__.co_firstlineno != defs[0].lineno or defs[0].lineno >= query.lineno):
                    return False
                definition, scope = defs[0], target.id
                if (not isinstance(definition, ast.FunctionDef) or definition.decorator_list
                        or not isinstance(definition.body[-1], ast.Return)
                        or not all(isinstance(s, ast.Assign) and len(s.targets)==1 and isinstance(s.targets[0], ast.Name)
                                   for s in definition.body[:-1])):
                    return False
                body = [s.value for s in definition.body]
            else:
                return False
            args = definition.args
            if (len(args.args) != 1 or args.posonlyargs or args.kwonlyargs or args.vararg or args.kwarg or args.defaults):
                return False
            key = scope, args.args[0].arg
            if bound or assignments.get(key):
                return False
            bound.add(key)
            ok = all(map(fixed, body))
            bound.remove(key)
            return ok

        remaining = 256

        def fixed(expr):
            nonlocal remaining
            remaining -= 1
            if remaining < 0:
                return False
            if isinstance(expr, ast.Constant):
                return type(expr.value) in (int, float, bool)
            if isinstance(expr, ast.Name):
                key = flow.names[expr]
                if key in bound:
                    return True
                writes = assignments.get(key, ())
                if key == ("<module>", expr.id) and expr.id in declared:
                    if (type(caller.f_globals.get(expr.id)) not in (int, float)
                            or len(writes) > 1 or (writes and writes[0][2] is not True)):
                        return False
                    drivers.add(expr.id)
                    return True
                if (caller.f_code.co_name == "<module>" and len(writes) == 1 and writes[0][2] is True
                        and expr.id not in flow.imports and expr.id not in flow.functions and expr.id not in flow.classes
                        and writes[0][0] < expr.lineno and writes[0][0] < query.lineno):
                    value = writes[0][1]
                    # A single assignment says nothing about later mutation
                    # of a list, including one hidden in a tuple or product.
                    if same_edge_source(value, shape, model):
                        return True
                    if not all(isinstance(n, (ast.Name, ast.Load, ast.Constant, ast.Tuple, ast.UnaryOp,
                                              ast.BinOp, ast.unaryop, ast.operator)) for n in ast.walk(value)):
                        return False
                    return fixed(value)
                # Only a literal supplied to this exact helper invocation.
                if (expr.id in declared or assignments.get(flow.names[expr]) or expr.id not in
                        caller.f_code.co_varnames[:caller.f_code.co_argcount + caller.f_code.co_kwonlyargcount]):
                    return False
                actual = argument(caller, expr.id)
                return bool(actual and all(isinstance(v, (ast.Tuple, ast.Load, ast.Constant, ast.UnaryOp,
                                                          ast.UAdd, ast.USub)) for v in ast.walk(actual[0])))
            if isinstance(expr, ast.Attribute):
                return (expr.attr in ("center_of_mass", "bbox", "length") and (
                    (edge is not None and flow.names.get(expr.value) == (edge, edge.id))
                    or (isinstance(expr.value, ast.Subscript) and fixed(expr.value))))
            if isinstance(expr, ast.Call):
                if isinstance(expr.func, ast.Name) and flow.names[expr.func] == ("<module>", expr.func.id):
                    name = expr.func.id
                    if name in ("len", "range", "int", "float", "abs", "min", "max") and builtin(name):
                        if expr.keywords and not (name in ("min", "max") and len(expr.keywords)==1
                                                  and expr.keywords[0].arg=="key" and callback(expr.keywords[0].value)):
                            return False
                        return all(map(fixed, expr.args))
                    if name in flow.functions:
                        return len(expr.args)==1 and not expr.keywords and fixed(expr.args[0]) and callback(expr.func)
                base = expr.func.value if isinstance(expr.func, ast.Attribute) else expr.func
                member = flow.math_members.get(base)
                return (member is not None and sys.modules.get("math") is math and not expr.keywords
                        and caller.f_globals.get(base.id) is (math if base is not expr.func else _MATH_MEMBERS[member])
                        and vars(math).get(member) is _MATH_MEMBERS[member] and all(map(fixed, expr.args)))
            return (isinstance(expr, (ast.Compare, ast.BoolOp, ast.BinOp, ast.UnaryOp, ast.Tuple, ast.List, ast.Subscript))
                    and all(fixed(child) for child in ast.iter_child_nodes(expr) if isinstance(child, ast.expr)))

        expressions = gen.ifs if isinstance(query, ast.ListComp) else query.elts if isinstance(query, ast.List) else [query]
        if all(map(fixed, expressions)):
            return drivers

    edge_query = None
    polyline = None
    for call in candidates:
        positional, keywords = [], {}
        try:
            for arg in call.args:
                if isinstance(arg, ast.Starred):
                    seq = alias(arg.value)
                    if not isinstance(seq, (ast.List, ast.Tuple)) or any(isinstance(a, ast.Starred) for a in seq.elts):
                        raise TypeError
                    positional.extend(seq.elts)
                else:
                    positional.append(arg)
            for kw in call.keywords:
                if kw.arg is not None:
                    keywords[kw.arg] = kw.value
                else:
                    mapping = alias(kw.value)
                    # A common way to reuse an explicit spline basis is
                    # basis = dict(u_knots=..., ...), then **basis. Only
                    # expand the built-in keyword constructor. Do not call it.
                    if (isinstance(mapping, ast.Call) and isinstance(mapping.func, ast.Name)
                            and mapping.func.id == "dict" and not mapping.args
                            and "dict" not in caller.f_locals and "dict" not in caller.f_globals
                            and caller.f_builtins.get("dict") is dict
                            and all(item.arg is not None for item in mapping.keywords)):
                        keywords.update((item.arg, item.value) for item in mapping.keywords)
                        continue
                    if not isinstance(mapping, ast.Dict) or not all(
                            isinstance(k, ast.Constant) and isinstance(k.value, str) for k in mapping.keys):
                        raise TypeError
                    keywords.update((k.value, v) for k, v in zip(mapping.keys, mapping.values))
            if (isinstance(call.func, ast.Call) or (isinstance(call.func, ast.Name)
                    and type(caller.f_locals.get(call.func.id, caller.f_globals.get(call.func.id))) is partial)):
                raise TypeError
            args = signature(fn).bind(*positional, **keywords)
        except TypeError:
            untraced.update(declared)
            continue
        if fn.__name__ == "make_polyline_rwire" and len(candidates) == 1:
            points, owner = resolve(args.arguments["points"], caller)
            closed, _ = resolve(args.arguments.get("closed", ast.Constant(False)), caller)
            if (isinstance(points, (ast.List, ast.Tuple)) and len(points.elts) >= 2
                    and isinstance(closed, ast.Constant) and type(closed.value) is bool):
                for row in points.elts:
                    point, _ = resolve(row, owner)
                    if (not isinstance(point, (ast.List, ast.Tuple)) or len(point.elts) != 3
                            or any(isinstance(x, ast.Starred) for x in point.elts)):
                        break
                else:
                    polyline = len(points.elts), closed.value
        for path, expr in args.arguments.items():
            if (path in ("edges", "edge_indices") and fn.__name__ in ("fillet", "chamfer", "smooth_fillet")
                    and len(candidates) == 1 and (drivers := edge_inputs(expr, args.arguments.get("shape"))) is not None):
                edge_query = path, drivers
            if path == "edges" and expr is _all_edges and isinstance(expr, ast.Call):
                continue
            # GraphSession takes shapes where Model may take a solid flag or edge indices.
            if path in {"shape", "body", "tool", "left", "right", "face_a", "face_b", "solids",
                        "profile", "profiles", "wire", "outer_wire", "inner_wires", "edge_a", "edge_b",
                        "curves", "guides", "shell", "faces_to_remove"} or (
                    path == "path" and fn.__name__ in ("sweep", "sweep_rsolid")) or (
                    path == "solid" and fn.__name__ in ("fillet_rsolid", "chamfer_rsolid", "shell_rsolid")) or (
                    path == "sections" and fn.__name__ == "loft_rshell") or (
                    path == "edges" and fn.__name__ in ("make_wire_from_edges_rwire", "filling_surface",
                                                       "fillet_rsolid", "chamfer_rsolid")) or (
                    path == "faces" and fn.__name__ in ("sew", "sew_faces_rshell")) or (
                    path == "value" and fn.__name__ == "capture_result"):
                # Variadic Boolean operands bind as a tuple of expressions.
                operands = expr if isinstance(expr, tuple) else (expr,)
                untraced.update(operand_selectors(operands, caller))
            if isinstance(expr, ast.AST):
                visit(path, expr)
    if not (refs or untraced or unknown_paths or pattern_call or grid_checks or polyline) and fn.__name__ not in ("make_circle_rface", "make_circle_rwire"):
        return {}
    result = dict(refs=refs, direct=direct, scales=scales)
    if edge_query and any(path.split(".")[0] == edge_query[0] for path in unknown_paths):
        result["_edge_query"] = edge_query
    if fn.__name__ in ("make_rectangle_rface", "make_rectangle_rwire") and len(candidates) == 1:
        # A public rectangle expands to four lines. Keep the construction
        # expressions, not just the sampled lengths of the resulting edges.
        def rectangle_corners():
            from ._engine.geometry.operations import _orthonormal_plane_axes

            vectors = {}
            for field, default in (("center", (0, 0, 0)), ("normal", (0, 0, 1))):
                if field not in args.arguments:
                    vectors[field] = [ast.Constant(v) for v in default]
                    continue
                vector, owner = resolve(args.arguments[field], caller)
                if not isinstance(vector, (ast.Tuple, ast.List)) or len(vector.elts) != 3:
                    return
                vectors[field] = [arithmetic(item, owner) for item in vector.elts]
            normal = [_linear(item) for item in vectors["normal"]]
            if any(not rule or rule[0] for rule in normal):
                return
            _, u, v = _orthonormal_plane_axes(tuple(rule[1] for rule in normal))
            width, height = (arithmetic(args.arguments[k], caller) for k in ("width", "height"))
            if None in (width, height, *vectors["center"]):
                return
            corners = []
            for sx, sy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                point = []
                for i, coordinate in enumerate(vectors["center"]):
                    for length, factor in ((width, sx * u[i]), (height, sy * v[i])):
                        if factor:
                            term = ast.BinOp(length, ast.Mult(), ast.Constant(float(factor) / 2))
                            coordinate = ast.BinOp(coordinate, ast.Add(), term)
                    rule = _linear(coordinate)
                    if rule is None or 0 in rule[0].values():
                        return
                    point.append(rule)
                corners.append(point)
            return corners

        if not (untraced or unknown_paths) and (corners := rectangle_corners()):
            covered = {name for point in corners for terms, _ in point for name in terms}
            if (all(path in ("width", "height") or path.startswith("center.") for path in refs)
                    and covered == {name for names in refs.values() for name in names}):
                result["rectangle"] = corners
                result["primitive"] = fn.__name__
        if "rectangle" not in result:
            untraced.update(declared if unknown_paths else (name for names in refs.values() for name in names))
    if projections:
        result["weight_projections"] = projections
    if polyline and not (untraced or unknown_paths):
        result["polyline"] = polyline
    if grid_checks:
        result["grid_checks"] = grid_checks
    if symbolic_inputs:
        result["symbolic_inputs"] = symbolic_inputs
    if untraced:
        result["untraced"] = sorted(untraced)
    if unknown_paths:
        result["unknown_paths"] = dict.fromkeys(unknown_paths, sorted(declared))
    if affines:
        result["affines"] = affines
    if combinations:
        result["combinations"] = combinations
    if fn.__name__ in ("make_circle_rface", "make_circle_rwire"):
        result["primitive"] = "make_circle_redge"
    if pattern_call:
        result["primitive"] = fn.__name__
    if shared_rows:
        # This call alone cannot prove how the other consumers used the list.
        return {"untraced": sorted(declared), "_row_candidate": (candidates[0], shared_rows, result)}
    return result


def _project_arguments(source, paths):
    """Carry scalar evidence into a suboperation by argument path, never by value."""
    return {field: {target: source[field][path] for path, target in paths.items() if path in source[field]}
            for field in ("refs", "direct", "scales", "affines", "combinations") if field in source}


@dataclass(frozen=True, eq=False)
class _PatternCall:
    op: str
    count: int
    params: dict


def _record_pattern(seed, outputs, count, *, direction=None, spacing=None, spacing_mm=None,
                    center=None, axis=None, total_rotation_angle=None):
    """Tag actual transform nodes, never the mutable list or serializable graph params."""
    from ._engine.foundation.expr import Var

    if type(count) is not int or not 2 <= count <= 2048 or len(outputs) != count:
        return
    parent = seed._get_runtime("graph.node")
    members = [item._get_runtime("graph.node") for item in outputs]
    if parent is None or any(n is None or len(n.inputs) != 1 or n.inputs[0] is not parent for n in members):
        return
    for vector in ((direction,) if direction is not None else (center, axis)):
        if (type(vector) not in (list, tuple) or len(vector) != 3
                or any(type(v) not in (int, float) or not isfinite(v) for v in vector)):
            return
    if direction is not None:
        if not isinstance(spacing, Var) and type(spacing) not in (int, float):
            return
        pitch = dict(mm=float(spacing_mm))
        if isinstance(spacing, Var):
            pitch["direct"] = spacing.name
        call = _PatternCall(_LINEAR_PATTERN, count, dict(direction=list(direction), spacing=pitch))
    else:
        if type(total_rotation_angle) not in (int, float) or not isfinite(total_rotation_angle):
            return
        call = _PatternCall(_RADIAL_PATTERN, count, dict(center=list(center), axis=list(axis),
                                                         total_rotation_angle=total_rotation_angle))
    for index, member in enumerate(members):
        object.__setattr__(member, "_pattern_member", (call, index))


def _pattern_topology(design):
    return (design["root"], [(n["id"], tuple(n["inputs"])) for n in design["nodes"]])


def _pattern_state(node):
    # Script and notebook publishers enrich feature labels before consumption.
    return {k: v for k, v in node.items() if k != "label"}


def _pattern_rows(groups, sources, declared, observed):
    rows = []
    for call, members in groups.items():
        if len(members) != call.count:
            continue
        source = sources.get(call)
        # The seed is proved by the actual input node. Its own dimensions
        # are independent of the arguments controlling the pattern.
        if observed and (not source or source.get("untraced") or set(source.get("unknown_paths", ())) - {"shape"}):
            continue
        paths = {k: v for k, v in source["refs"].items() if k != "shape"} if source else {}
        if paths.keys() - ({"spacing"} if call.op == _LINEAR_PATTERN else set()):
            continue
        params = call.params.copy()
        direct = None
        if call.op == _LINEAR_PATTERN:
            pitch = params["spacing"] = params["spacing"].copy()
            direct = pitch.get("direct")
            if paths:
                name = source.get("direct", {}).get("spacing")
                if not name or paths["spacing"] != [name] or direct not in (None, name):
                    continue
                direct = pitch["direct"] = name
            if direct is not None:
                parameter = declared.get(direct)
                if (direct not in observed or not parameter
                        or parameter.get("unit_scale", 1) != _LENGTH_UNITS.get(parameter.get("unit", "mm"))
                        or parameter["value"] * parameter.get("unit_scale", 1) != pitch["mm"]):
                    continue
        ordered = [members[i] for i in range(call.count)]
        first = ordered[0]
        if any(n["inputs"] != first["inputs"] or n["frame"] != first["frame"] or n.get("untraced_parameters")
               or n["op"] != ("make_translate_rshape" if i == 0 or call.op == _LINEAR_PATTERN else "make_rotate_rshape")
               for i, n in enumerate(ordered)):
            continue
        if direct is None:
            if any(n["parameter_refs"] for n in ordered):
                continue
        else:
            moving = {f"vector.{i}": [direct] for i, v in enumerate(params["direction"]) if v}
            if first["parameter_refs"] or any(
                    n["parameter_refs"] != moving or
                    (n.get("direct_parameters", {}).keys() | n.get("parameter_scales", {}).keys()) != moving.keys()
                    for n in ordered[1:]):
                continue
        rows.append(dict(op=call.op, seed=first["inputs"][0], outputs=[n["id"] for n in ordered],
                         count=call.count, frame=first["frame"], **params))
    return rows


def _linear_pattern_copy(source, index, factors):
    """Project one observed spacing onto the local vector of its translation."""
    refs = source["refs"]
    unknown = set(source.get("untraced", ()))
    direction = set()
    for paths in (refs, source.get("unknown_paths", {})):
        for path, names in paths.items():
            if path.split(".")[0] == "direction":
                direction.add(path)
                unknown.update(names)
            elif path == "count":
                unknown.update(names)
    result = {"untraced": unknown}
    if index == 0:
        return result
    unknown.update(source.get("unknown_paths", {}).get("spacing", ()))
    names = refs.get("spacing", ())
    if direction or factors is None:
        unknown.update(names)
        # Normalization couples every moving axis, including a slider whose
        # component is currently zero. A literal zero on another axis stays fixed.
        coupled = list(dict.fromkeys([*names, *(n for path in refs if path in direction for n in refs[path])]))
        result["refs"] = {f"vector.{axis}": coupled for axis in range(3)
                          if (factors is not None and factors[axis]) or "direction" in direction
                          or f"direction.{axis}" in direction}
        result["variable_direction"] = True
        return result
    if not names:
        return result
    paths = {f"vector.{axis}": factor for axis, factor in enumerate(factors) if factor}
    result["refs"] = dict.fromkeys(paths, names)
    result["pattern"] = {}
    if formula := source.get("combinations", {}).get("spacing"):
        terms, offset = formula
        result["pattern"] = {p: ({n: k * v for n, v in terms.items()}, k * offset) for p, k in paths.items()}
    return result


@dataclass(frozen=True, eq=False)
class _Operation:
    op: str
    inputs: tuple
    params: dict
    frame: dict
    param_exprs: dict
    _frame_inputs: tuple = ()
    _workplane: tuple[object, str] | None = None
    _row_reads: tuple = ()


def _surface_reads(caller, model, points):
    """Witness actual tuple identities without retaining the caller or mutable grid."""
    try:
        calls, _, _, _, flow = _source_calls("".join(linecache.getlines(caller.f_code.co_filename)))
    except (SyntaxError, RecursionError):
        return ()
    if not flow.row_reads:
        return ()
    exact = _calls_at(calls, caller, None, None, exact_only=True)
    if not exact or type(points) not in (list, tuple) or not exact[0].args:
        return ()
    call = exact[0]
    if not isinstance(call.args[0], (ast.List, ast.Tuple)):
        return ()
    reads = []
    for index, read in enumerate(call.args[0].elts):
        if read not in flow.row_reads or call not in flow.row_reads[read][1]:
            continue
        if caller.f_locals.get(call.func.value.id, caller.f_globals.get(call.func.value.id)) is not model:
            continue
        row = caller.f_locals.get(read.id)
        if (type(row) is list and index < len(points) and points[index] is row
                and all(type(p) is tuple and len(p) == 3 and all(type(x) in (int, float) for x in p) for p in row)):
            reads.append((call, read.id, id(caller), id(row), tuple(row)))
    return tuple(reads)


def _snapshot(value, path, expressions):
    if isinstance(value, (tuple, list)):
        return [_snapshot(item, f"{path}.{i}", expressions) for i, item in enumerate(value)]
    if isinstance(value, dict):
        return {k: _snapshot(item, f"{path}.{k}" if path else k, expressions) for k, item in value.items()}
    if not isinstance(value, Real) and hasattr(value, "tolist"):
        return _snapshot(value.tolist(), path, expressions)
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if not isinstance(value, Real):
        from ._engine.foundation.expr import ScalarExprBase
        if not isinstance(value, ScalarExprBase):
            raise ValueError(f"Non-portable argument {path}")
        expressions[path] = value
    number = float(value)
    if not isfinite(number):
        raise ValueError(f"Non-finite argument {path}")
    return number


def _selected_edges(shape, indices):
    """Snapshot the input body's evaluated edges before the native session closes."""
    session = shape._session
    # Both operations and subshapes use TopExp::MapShapes in the same order.
    edges = session.subshapes(shape._handle, 6)
    selected = []
    for index in indices:
        if not 0 <= index < len(edges):
            raise ValueError("Unresolved source edge")
        edge = edges[index]
        vertices = session.subshapes(edge, 7)
        if len(vertices) not in (1, 2):
            raise ValueError("Unresolved source edge endpoints")
        endpoints = [session.center_of_mass(vertex) for vertex in vertices]
        if len(endpoints) == 1:
            endpoints.append(endpoints[0])
        length = session.length(edge)
        if length <= 0:
            raise ValueError("Degenerate source edge")
        selected.append(dict(index=index, length=length, center=session.center_of_mass(edge), endpoints=endpoints))
    return selected


def _record(fn):
    """Keep immutable argument snapshots without retaining native handles or the session."""
    from .native import NativeSession

    sig = signature(fn)
    native_bezier = NativeSession.bezier_surface

    @wraps(fn)
    def build(self, *args, **kwargs):
        from .frontend import Model, Shape
        from .frame import WORLD_FRAME, Workplane
        from .native import NativeError

        bound = sig.bind(self, *args, **kwargs)
        bound.apply_defaults()
        values = bound.arguments
        del values["self"]
        # Iterables such as closed_wire generators must be consumed exactly once.
        for key in ("curves", "profiles", "guides", "faces", "edges", "edge_indices", "shapes"):
            if key in values and values[key] is not None:
                values[key] = tuple(values[key])
        # A custom delegate can replace a pole for the duration of the call
        # and restore it before the recorder sees the returned surface.
        row_session = None
        if type(self) is Model and build is Model.bezier_surface and _capture_inputs.get()[0]:
            session = self.session
            if type(session) is NativeSession and getattr_static(session, "bezier_surface", None) is native_bezier:
                row_session = session
        result = fn(self, **values)
        if isinstance(self, Workplane):
            frame = self.frame
            if fn.__name__ == "extrude":
                values.update(zip("xyz", values.pop("vector")))
            if fn.__name__ == "circle_profile":
                values["normal"] = (0, 0, 1)
        else:
            frame = WORLD_FRAME
        inputs, params, expressions = [], {}, {}
        for key, value in values.items():
            if isinstance(value, Shape):
                inputs.append(value._design)
            elif isinstance(value, tuple) and value and isinstance(value[0], Shape):
                inputs.extend(item._design for item in value)
                if fn.__name__ == "gordon_surface":
                    params[key + "_count"] = len(value)
            else:
                params[key] = value
        try:
            if fn.__name__ in ("fillet", "chamfer") and isinstance(self, Model):
                key = "edges" if params["edges"] is not None else "edge_indices"
                if not params[key]:
                    # An empty native index array also means all edges.
                    params[key] = None
                elif values["shape"]._design is not None:
                    params[key] = [integer_index(i) for i in params[key]]
                    params["selected_edges"] = _selected_edges(values["shape"], params[key])
            snapshot = _snapshot(params, "", expressions)
        except (TypeError, ValueError, OverflowError, NativeError):
            # A valid kernel result may lack portable arguments or selection evidence.
            return result
        reads = ()
        if row_session is not None and result._session is row_session:
            reads = _surface_reads(sys._getframe(1), self, values["points"])
        operation = _Operation(fn.__name__, tuple(inputs), snapshot, frame.to_dict(), expressions,
                               getattr(frame, "_frame_inputs", ()), getattr(frame, "_workplane", None), reads)
        object.__setattr__(result, "_design", operation)
        references = _model_references.get()
        if references is not None:
            # The notebook bridge cannot wrap individual Model instances. Record
            # the bound signature here, while the caller still identifies the cell.
            declared, _ = _capture_inputs.get()
            caller = sys._getframe(1)
            if caller.f_globals.get("__name__", "").startswith("cadflow."):
                source = {"untraced": sorted(declared)}
            else:
                source = design_dependencies(fn.__get__(self), caller, declared)
            references.append((result, source))
        return result

    build._cadflow_recorded = True
    return build


def _graph_expressions(value, graph, path=""):
    if isinstance(value, dict) and "expr_id" in value:
        expr = graph.get(value["expr_id"]) if graph is not None else None
        if expr is None:
            raise ValueError(f"Missing expression at {path}")
        yield path, expr
    elif isinstance(value, (dict, list, tuple)):
        for key, item in (value.items() if isinstance(value, dict) else enumerate(value)):
            yield from _graph_expressions(item, graph, f"{path}.{key}" if path else str(key))


def _variables(expr):
    from ._engine.foundation.expr import Expr, Var

    if isinstance(expr, Var):
        parameter = dict(name=expr.name, value=expr.default)
        if expr.unit is not None:
            parameter["unit"] = expr.unit.symbol
            parameter["unit_scale"] = expr.unit.scale_to_canonical
        yield parameter
    elif isinstance(expr, Expr):
        for arg in expr.args:
            yield from _variables(arg)


def _text(value):
    """Keep display labels and identifiers within v2's 256 UTF-16 code units."""
    value = "".join(" " if ord(c) < 32 else c for c in value).strip()
    encoded = value.encode("utf-16-le")
    if len(encoded) <= 512:
        return value
    suffix = blake2s(encoded, digest_size=8).hexdigest()
    return encoded[:478].decode("utf-16-le", errors="ignore") + ":" + suffix


_LENGTH_FIELDS = {
    "box": "width depth height", "make_box_rsolid": "width depth height bottom_face_center",
    "cylinder": "radius height", "make_cylinder_rsolid": "radius height bottom_face_center",
    "sphere": "radius", "make_sphere_rsolid": "radius center",
    "cone": "radius1 radius2 height", "make_cone_rsolid": "bottom_radius top_radius height bottom_face_center",
    "make_point_rvertex": "x y z", "translate": "x y z", "extrude": "x y z",
    "make_translate_rshape": "vector", "make_extrude_rsolid": "distance",
    "rotate": "origin", "revolve": "origin", "make_rotate_rshape": "origin", "make_revolve_rsolid": "origin",
    "mirror": "origin", "make_mirror_rshape": "plane_origin", "scale": "center",
    "fillet": "radius", "chamfer": "distance", "smooth_fillet": "setback", "shell": "thickness",
    "make_line_redge": "start end", "make_segment_wire": "start end",
    "arc": "start middle end", "make_three_point_arc_redge": "start middle end",
    "make_three_point_arc_wire": "start middle end", "make_angle_arc_redge": "radius center",
    "make_angle_arc_wire": "radius center", "circle_profile": "radius center",
    "make_circle_redge": "radius center", "make_circle_face": "radius center", "make_circle_wire": "radius center",
    "make_rectangle_face": "width height center", "make_rectangle_wire": "width height center",
    "helix": "radius height pitch center", "make_helix_redge": "radius height pitch center",
    "make_helix_wire": "radius height pitch center", "polyline": "points", "make_polyline_wire": "points",
    "interpolate": "points", "make_interpolated_spline_redge": "points", "make_interpolated_spline_wire": "points",
    "bspline": "control_points", "make_spline_redge": "control_points", "make_spline_wire": "control_points",
    "fit_surface": "points", "bezier_surface": "points", "fit_point_grid_rface": "points",
    "make_bezier_surface_rface": "control_points", "make_bspline_surface_rface": "control_points",
}
_LENGTH_UNITS = {"mm": 1, "cm": 10, "m": 1000, "in": 25.4, "ft": 304.8}


def _combination(actual, names, formula, canonical, declared):
    coefficients, offset = formula
    if (not 2 <= len(names) <= 16 or len(coefficients) != len(names) or coefficients.keys() != set(names)
            or not isfinite(offset) or not abs(actual) <= float_info.max):
        return None
    terms, contributions = [], []
    for name in names:
        parameter = declared[name]
        unit = parameter.get("unit_scale", 1)
        if type(unit) not in (int, float) or unit != _LENGTH_UNITS.get(parameter.get("unit", "mm")):
            return None
        scale = coefficients[name] if canonical else coefficients[name] / unit
        value = parameter["value"]
        if not isfinite(scale) or scale == 0 or type(value) not in (int, float) or not abs(value) <= float_info.max:
            return None
        terms.append(dict(parameter=name, scale=scale))
        contributions.append(float(value) * unit * scale)
    magnitude = sum(map(abs, contributions))
    expected = sum(contributions) + offset
    tolerance = 1e-12 * max(1, abs(actual), abs(offset), magnitude)
    if isfinite(magnitude) and abs(actual - expected) <= tolerance:
        return dict(terms=terms, offset_mm=offset)


def _grid_matches(params, checks, symbolic, declared):
    """Compare every expanded row and scalar, including unparameterized coordinates."""
    values = dict(params)
    for path, check in checks.items():
        actual = values.get(path)
        if isinstance(check, int):
            if not isinstance(actual, list) or len(actual) != check:
                return False
            values.update((f"{path}.{i}", value) for i, value in enumerate(actual))
            continue
        if type(actual) not in (int, float):
            return False
        coefficients, offset = check
        if path in symbolic and coefficients:
            # A Var may convert a raw script input to canonical units.
            if actual != float(symbolic[path]):
                return False
            continue
        terms = []
        for name, scale in coefficients.items():
            value = declared.get(name, {}).get("value")
            if type(value) not in (float, int) or not abs(value) <= float_info.max:
                return False
            terms.append(value * scale)
        magnitude = max(abs(offset), sum(map(abs, terms)))
        if not isfinite(magnitude) or not isclose(actual, sum(terms) + offset,
                                                  rel_tol=2*float_info.epsilon, abs_tol=2*float_info.epsilon*magnitude):
            return False
    return True


def _weight_parameter(parameter):
    from ._engine.foundation.units import get_unit

    try:
        unit = get_unit(parameter.get("unit", "1"))
    except ValueError:
        return False
    return unit.dimension.is_dimensionless and parameter.get("unit_scale", 1) == unit.scale_to_canonical


def _has_numeric_leaf(value):
    if isinstance(value, list):
        return any(_has_numeric_leaf(item) for item in value)
    return type(value) in (float, int)


def _bindings(feature, paths, identifiers, rules, linear, formulas, canonical, declared):
    """Bare numbers enter CAD unchanged. Unit-bearing Vars already use canonical units."""
    refs, direct, scales, affines, combinations = {}, {}, {}, {}, {}
    lengths = _LENGTH_FIELDS.get(feature["op"], "").split()
    for path, names in paths.items():
        item = feature["params"]
        for key in path.split("."):
            if isinstance(item, dict) and key in item:
                item = item[key]
            elif isinstance(item, list) and key.isdecimal() and int(key) < len(item):
                item = item[int(key)]
            else:
                item = None
                break
        known = [name for name in names if name in declared]
        if not known:
            continue
        if isinstance(item, list):
            # An unresolved point or grid has no proven per-coordinate formula.
            pending = [(path, item)]
            while pending:
                prefix, values = pending.pop()
                for index, coordinate in enumerate(values):
                    key = f"{prefix}.{index}"
                    if isinstance(coordinate, list):
                        pending.append((key, coordinate))
                    elif type(coordinate) in (int, float):
                        refs[key] = known
            continue
        if type(item) not in (int, float):
            continue
        refs[path] = known
        # A separate opaque input can mark the entire feature uncertain. Keep
        # proven single-field provenance. Consumers still exclude untraced
        # drivers, and variable pattern directions never reach this as rules.
        if known != names:
            continue
        weight = feature["op"] in _POLE_SURFACES and path.startswith("weights.")
        if weight and (path.count(".") != 2 or len(names) != 1 or not _weight_parameter(declared[names[0]])
                       or "weights" in paths or path.rsplit(".", 1)[0] in paths
                       or names[0] in feature.get("untraced_parameters", ())):
            continue
        if path in formulas and path.split(".")[0] in lengths:
            if set(names).intersection(feature.get("untraced_parameters", ())):
                continue
            combination = _combination(item, names, formulas[path], path in canonical, declared)
            if combination is not None:
                combinations[path] = combination
            continue
        if path in linear and len(names) == 1:
            name = names[0]
            parameter = declared[name]
            unit = parameter.get("unit_scale", 1)
            coefficient, offset = linear[path]
            if weight:
                if offset != 0:
                    continue
            elif path.split(".")[0] not in lengths or unit != _LENGTH_UNITS.get(parameter.get("unit", "mm")):
                continue
            scale = coefficient if path in canonical else coefficient / unit
            contribution = parameter["value"] * unit * scale
            expected = contribution + offset
            # Folding grid offsets changes addition order. Near cancellation
            # the rounding error is relative to the terms, not their sum.
            tolerance = 0
            if feature["op"] in _POLE_SURFACES:
                tolerance = 2 * float_info.epsilon * max(abs(contribution), abs(offset))
            if not (isfinite(scale) and isfinite(offset)
                    and isclose(item, expected, rel_tol=2*float_info.epsilon, abs_tol=tolerance)):
                continue
            if scale == 0:
                continue
            if offset == 0:
                scales[path] = dict(parameter=name, op="multiply", constant=scale)
            else:
                affines[path] = dict(parameter=name, scale=scale, offset_mm=offset)
            continue
        rule = rules.get(path)
        name = rule["parameter"] if rule else identifiers.get(path)
        if name is None or names != [name]:
            continue
        parameter = declared[name]
        raw = parameter["value"]
        unit_scale = parameter.get("unit_scale", 1)
        if path in canonical:
            raw *= unit_scale
            unit_scale = 1
        if rule:
            k = rule["constant"]
            raw = raw / k if rule["op"] == "divide" else raw * k
        if item != raw:
            continue
        if rule:
            constant = k * unit_scale if rule["op"] == "divide" else k / unit_scale
            if isfinite(constant) and constant != 0:
                scales[path] = dict(rule, constant=constant)
        elif unit_scale != 1:
            scales[path] = dict(parameter=name, constant=unit_scale, op="divide")
        else:
            direct[path] = name
    return refs, direct, scales, affines, combinations


def _role(op, operands):
    # Describe only the actual circular tool. No claim about through depth or contact.
    if op not in ("cut", "union", "make_cut_rsolid", "make_union_rsolid") or len(operands) != 2:
        return None
    tool = operands[1]
    while tool.op in ("translate", "rotate", "mirror", "scale", "make_translate_rshape",
                      "make_rotate_rshape", "make_mirror_rshape") and len(tool.inputs) == 1:
        tool = tool.inputs[0]
    if tool.op in ("extrude", "make_extrude_rsolid") and len(tool.inputs) == 1:
        tool = tool.inputs[0]
        while tool.op in ("face", "make_face_from_wire_rface", "make_wire_from_edges_rwire") and len(tool.inputs) == 1:
            tool = tool.inputs[0]
        if tool.op not in ("circle_profile", "make_circle_redge", "make_circle_face", "make_circle_wire"):
            return None
    elif tool.op not in ("cylinder", "make_cylinder_rsolid"):
        return None
    return "hole" if op in ("cut", "make_cut_rsolid") else "boss"


def design_record(value, *, names=None, labels=(), parameters=(), references=()) -> dict[str, Any]:
    """Snapshot one Shape or graph-backed result. Raises ValueError for incomplete lineage.

    names maps stable source names to shapes. labels and references are pairs of a
    shape and a feature label or declared numeric argument dependencies respectively.
    For a linear pattern, pair its outputs at call time with the call's dependencies.
    Model arguments use world space except for Workplane methods, which store local
    arguments in their frame. GraphSession arguments follow the recorded operation.
    For proven multi-parameter lengths, parameter_combinations lists coefficients in
    parameter_refs order, applied to each parameter in millimetres before adding offset_mm.
    """
    from .frontend import Shape
    from .frame import WORLD_FRAME

    if isinstance(references, _CaptureReferences):
        references._workplane_capture = None
        references._slope_capture = None
        references._pattern_capture = None
    native = isinstance(value, Shape)

    def operation(shape):
        if isinstance(shape, Shape):
            return shape._design
        if native:
            return None
        runtime = getattr(shape, "_get_runtime", None)
        return runtime("graph.node") if callable(runtime) else None

    root = operation(value)
    if root is None:
        raise ValueError("Missing design history for result")
    graph = None if native else value._get_runtime("graph.expressions")
    aliases = {}
    for name, shape in (names or {}).items():
        if name.isidentifier() and not name.startswith("_") and (node := operation(shape)) is not None:
            aliases.setdefault(id(node), name)
    sections = {id(operation(shape)): _text(label) for shape, label in labels if label}
    bindings = {}
    pattern_sources = {}
    pattern_groups = defaultdict(dict)
    identities = defaultdict(set)
    observed_rows = defaultdict(Counter)
    candidates_by_node = {}
    for shape, refs in references:
        if not native and refs.get("primitive") in _PATTERNS:
            if isinstance(references, _CaptureReferences) and shape:
                first = getattr(operation(shape[0]), "_pattern_member", None)
                if first and first[0].op == refs["primitive"]:
                    call = first[0]
                    if (len(shape) == call.count and call not in pattern_sources
                            and all(getattr(operation(item), "_pattern_member", None) == (call, i)
                                    for i, item in enumerate(shape))):
                        pattern_sources[call] = refs
                    else:
                        pattern_sources[call] = None
            if refs["primitive"] == _RADIAL_PATTERN:
                missing = set(refs.get("untraced", ()))
                for arguments in (refs["refs"], refs.get("unknown_paths", {})):
                    for path, drivers in arguments.items():
                        if path != "shape":
                            missing.update(drivers)
                for copy in shape:
                    node = operation(copy)
                    if getattr(node, "_pattern_member", None):
                        bindings[id(node)] = {"untraced": missing}
                continue
            for copy in shape:
                node = operation(copy)
                if node is None:
                    continue
                placement = copy._get_runtime("design.linear_pattern")
                if node.op != "make_translate_rshape" or placement is None:
                    raise ValueError("Unresolved linear pattern dependencies")
                bindings[id(node)] = _linear_pattern_copy(refs, *placement)
            continue
        node = operation(shape)
        if node is None:
            continue
        if refs.get("identity"):
            # The input operation still owns its bindings. Only the elided
            # operation's scalar dependencies belong in the uncertainty set.
            missing = identities[id(node)]
            missing.update(refs.get("untraced", ()))
            arguments = (refs.get("refs", {}), refs.get("unknown_paths", {}))
            # A fixed zero angle makes the choice of axis and origin immaterial.
            if refs["identity"] == "rotate_shape" and not any("angle" in paths for paths in arguments):
                continue
            for paths in arguments:
                for path, inputs in paths.items():
                    if path != "shape":
                        missing.update(inputs)
            continue
        if not native and "rectangle" in refs:
            def project_edge(edge, start, end):
                paths, linear, formulas = {}, {}, {}
                for side, point in (("start", start), ("end", end)):
                    for axis, (terms, offset) in enumerate(point):
                        if not terms.keys() <= values.keys():
                            return
                        expected = offset + sum(scale * values[k] for k, scale in terms.items())
                        if not isclose(edge.params[side][axis], expected, rel_tol=2*float_info.epsilon):
                            return
                        if terms:
                            path = f"{side}.{axis}"
                            paths[path] = list(terms)
                            if len(terms) == 1:
                                linear[path] = next(iter(terms.values())), offset
                            else:
                                formulas[path] = terms, offset
                return dict(refs=paths, affines=linear, combinations=formulas)

            drivers = {name for group in refs["refs"].values() for name in group}
            wire = node
            if (refs["primitive"] == "make_rectangle_rface"
                    and node.op == "make_face_from_wire_rface" and len(node.inputs) == 1):
                wire, = node.inputs
            edges = wire.inputs
            if ((wire is not node or refs["primitive"] == "make_rectangle_rwire")
                    and wire.op == "make_wire_from_edges_rwire" and len(edges) == 4
                    and len({id(edge) for edge in edges}) == 4
                    and all(edge.op == "make_line_redge" and not edge.inputs for edge in edges)
                    and all(drivers.issuperset(bindings.get(id(part), {}).get("untraced", ()))
                            for part in (wire, *edges))):
                parameters = tuple(parameters)
                values = {p["name"]: p["value"] for p in parameters}
                corners = refs["rectangle"]
                projected = {id(edge): project_edge(edge, corners[i], corners[(i + 1) % 4])
                             for i, edge in enumerate(edges)}
                # Do not replace any internal evidence on a partial match.
                if all(projected.values()):
                    bindings.update(projected)
                    bindings[id(wire)] = {}
                    bindings[id(node)] = {}
                    continue
            refs = {"untraced": sorted(drivers.union(bindings.get(id(node), {}).get("untraced", ())))}
        if not native and "polyline" in refs:
            count, closed = refs["polyline"]
            edges = node.inputs
            # GraphSession emits successive lines and, optionally, last -> first.
            # Keep internal uncertainty intact unless the whole expansion matches.
            expected = count if closed and count > 2 else count - 1
            if (node.op == "make_wire_from_edges_rwire" and len(edges) == expected
                    and all(edge.op == "make_line_redge" for edge in edges)):
                for i, edge in enumerate(edges):
                    paths = {f"points.{index}.{axis}": f"{end}.{axis}"
                             for end, index in (("start", i), ("end", (i + 1) % count)) for axis in range(3)}
                    bindings[id(edge)] = _project_arguments(refs, paths)
                bindings[id(node)] = {}
                continue
        if not native and refs.get("primitive") == "make_circle_redge":
            # GraphSession expands a circular profile into edge, wire and face.
            # Only the edge stores the original center and radius.
            if node.op == "make_face_from_wire_rface" and len(node.inputs) == 1:
                bindings[id(node)] = refs
                node = node.inputs[0]
            if node.op == "make_wire_from_edges_rwire" and len(node.inputs) == 1:
                bindings[id(node)] = {}
                node = node.inputs[0]
            if node.op != "make_circle_redge":
                raise ValueError("Unresolved circular profile dependencies")
        if native and "_row_candidate" in refs:
            call, rows, candidate = refs["_row_candidate"]
            required = []
            for site, name, frame_id, row_id, points in node._row_reads:
                if site is call and name in rows:
                    # Strong tuple references on the operations keep these
                    # identities alive, even after an equal-valued replacement.
                    token = frame_id, row_id, tuple(map(id, points))
                    observed_rows[token][site] += 1
                    required.append((token, rows[name]))
            if len(required) == len(rows):
                candidates_by_node[id(node)] = candidate, required
        bindings[id(node)] = refs
    complete = {token: sites.keys() for token, sites in observed_rows.items() if all(n == 1 for n in sites.values())}
    for key, (candidate, required) in candidates_by_node.items():
        if all(complete.get(token) == sites for token, sites in required):
            bindings[key] = candidate
    declared = {}

    def declare(parameter):
        name = parameter["name"]
        previous = declared.setdefault(name, dict(parameter))
        if any(previous[k] != v for k, v in parameter.items() if k in previous):
            raise ValueError(f"Conflicting parameter {name}")
        previous.update(parameter)
        return name

    for parameter in parameters:
        if parameter.get("unit") and "unit_scale" not in parameter:
            from ._engine.foundation.units import get_unit

            try:
                factor = get_unit(parameter["unit"]).scale_to_canonical
            except ValueError:
                # Script annotations can also contain display-only units.
                factor = None
            if factor is not None and factor != 1:
                parameter = dict(parameter, unit_scale=factor)
        declare(parameter)

    ids, nodes, counts, pending, uncertain = {}, [], Counter(), [], []
    result_inputs = set()
    if isinstance(references, _CaptureReferences) and references.flow:
        # Any visible alias may be the result of choosing among shapes.
        # The selected constructor alone cannot explain that choice.
        flow = references.flow
        results, observed, actuals = [], [], {}
        namespace = names or {}
        caller = sys._getframe(1)
        # The publisher invokes design_record from an export_step profile hook.
        # Resolve the actual call in the producing frame, not the hook's locals.
        def in_entry(frame):
            filename = frame.f_code.co_filename
            return filename == references.entry or (not filename.startswith("<")
                                                     and str(Path(filename).resolve()) == references.entry)

        export_frame = via = None
        while caller and not in_entry(caller):
            if caller.f_code.co_name == "export_step" and caller.f_globals.get("__name__", "").startswith("cadflow."):
                export_frame = caller
            via = caller
            caller = caller.f_back
        if caller:
            namespace = {**caller.f_globals, **caller.f_locals, **namespace}
            # Resolve helper parameters against this invocation, including a
            # selected shape passed straight into save(...) without an alias.
            frame = caller
            while frame.f_back and in_entry(frame.f_back):
                outer = frame.f_back
                code = frame.f_code
                namespace = {**outer.f_locals, **namespace}
                calls = _calls_at(references.calls, outer, code.co_name, frame)
                definitions = [d for d in flow.functions.get(code.co_name, ())
                               if d.lineno == code.co_firstlineno and isinstance(d, ast.FunctionDef)]
                if len(calls) == len(definitions) == 1:
                    definition = definitions[0]
                    values = _argument_map(definition, calls[0], definition in flow.methods)
                    for name, expr in (values or {}).items():
                        actuals[definition if definition in flow.methods else definition.name, name] = expr
                frame = outer
            for call in _calls_at(references.calls, caller, None, sys._getframe()):
                func = call.func
                if export_frame and via is not export_frame:
                    # An external exporter may take a path, options and the
                    # shape in any order. Only follow actuals passed to formals
                    # holding this result in the live helper invocation.
                    code = via.f_code
                    formals = code.co_varnames[:code.co_argcount + code.co_kwonlyargcount]
                    arguments = {name: via.f_locals.get(name) for name in formals}
                    matches = {name for name, arg in arguments.items() if arg is value}
                    # Variadic arguments follow the fixed formals in co_varnames.
                    # They can supply alternative shapes, even when a fixed
                    # formal holds the object that happened to be exported.
                    candidates = list(arguments.values())
                    offset = len(formals)
                    if code.co_flags & CO_VARARGS:
                        candidates.extend(via.f_locals[code.co_varnames[offset]])
                        offset += 1
                    if code.co_flags & CO_VARKEYWORDS:
                        candidates.extend(via.f_locals[code.co_varnames[offset]].values())
                    # Matching the observed object does not explain how the
                    # exporter chose between distinct shape arguments.
                    if any(isinstance(arg, Shape) or (not native and operation(arg) is not None)
                           for arg in candidates if arg is not value):
                        continue
                    if isinstance(func, ast.Name):
                        target = namespace.get(func.id)
                    elif (isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name)
                          and isinstance(namespace.get(func.value.id), ModuleType)):
                        target = getattr_static(namespace[func.value.id], func.attr, None)
                    else:
                        continue
                    bound = type(target) is MethodType
                    if bound:
                        target = target.__func__
                    if type(target) is not FunctionType or target.__code__ is not code:
                        continue
                    if any(isinstance(arg, ast.Starred) for arg in call.args):
                        continue
                    results.extend(arg for name, arg in zip(formals[int(bound):code.co_argcount], call.args)
                                   if name in matches)
                    results.extend(kw.value for kw in call.keywords if kw.arg in matches)
                    continue
                op = getattr(func, "attr", getattr(func, "id", None))
                if isinstance(func, ast.Name):
                    target = namespace.get(func.id)
                    if type(target) is MethodType and target.__self__ is value and target.__func__ is Shape.export_step:
                        results.append(func)
                        continue
                    if target is getattr(sys.modules["cadflow"], "export_step", None) and target is not None:
                        op = "export_step"
                if op not in ("design_record", "export_step"):
                    continue
                if isinstance(func, ast.Attribute) and not (
                        isinstance(func.value, ast.Name) and namespace.get(func.value.id) is sys.modules["cadflow"]):
                    argument = func.value
                else:
                    argument = call.args[0] if call.args else next(
                        (kw.value for kw in call.keywords if kw.arg in ("value", "shapes")), None)
                if isinstance(argument, (ast.Subscript, ast.BoolOp, ast.IfExp, ast.Call, ast.Attribute, ast.Name)):
                    results.append(argument)
        for name, shape in (names or {}).items():
            if shape is not value:
                continue
            if caller and name in caller.f_code.co_freevars:
                owner = caller.f_back
                while owner and in_entry(owner) and name not in owner.f_code.co_cellvars:
                    owner = owner.f_back
                scope = owner.f_code.co_name if owner and in_entry(owner) else "<module>"
            elif caller and name in caller.f_locals:
                scope = caller.f_code.co_name
            else:
                scope = "<module>"
            key = (scope, name)
            writes = flow.writes.get(key, ())
            if not caller and name in flow.cell_writes:
                key, writes = ("_", name), flow.cell_writes[name]
            elif not caller and not writes:
                writes = [expr for (_, local), values in flow.writes.items() if local == name for expr in values]
            if caller:
                writes = [v for v in writes if getattr(v, "lineno", 0) <= caller.f_lineno]
            observed.append((key, writes))
        result_inputs = _selection_inputs(flow, results, references.declared, namespace, references.builders,
                                          aliases=observed, result=value, helpers=references.helpers, actuals=actuals)
        if export_frame and not results:
            result_inputs.update(references.declared)

    workplanes = {}
    exact_slopes = []

    if not native and isinstance(references, _CaptureReferences) and references._full_edges:
        # Only this snapshot's unique internal placeholder can be discharged.
        # Frame, identity, control-flow and public operand evidence stay intact.
        observations = Counter(id(operation(s)) for s, _ in references)
        for parent, dag, selectors in references._full_edges:
            if dag.get_node(parent.node_id) is not parent:
                continue
            for node, evidence in selectors:
                key = id(node)
                if (observations[key] == 1 and bindings.get(key) is evidence and set(evidence) == {"untraced"}
                        and set(evidence["untraced"]) == references.declared and dag.get_node(node.node_id) is node
                        and dag.downstream_nodes(node.node_id) == [parent.node_id]):
                    bindings[key] = {}

    fixed_geometry = set()

    def visit(node):
        if node is None:
            raise ValueError("Missing design history for operand")
        key = id(node)
        if key in ids:
            return ids[key]
        operands = node.inputs
        params = _snapshot(node.params, "", {})
        if native:
            frame = node.frame
            expressions = node.param_exprs.items()
        else:
            if node.output_count != 1 or node.op.startswith(("import_", "read_")):
                raise ValueError(f"Unsupported design operation {node.op}")
            if "input_refs" in params:
                by_id = {item.node_id: item for item in operands}
                refs = params.pop("input_refs")
                if any(ref["output_slot"] != 0 or ref["node_id"] not in by_id for ref in refs):
                    raise ValueError("Unresolved graph operand")
                operands = tuple(by_id[ref["node_id"]] for ref in refs)
            if (params.get("input_count", len(operands)) != len(operands)
                    or ("tool_count" in params and params["tool_count"] + 1 != len(operands))
                    or (node.op == "sew_faces_rshell" and params.get("face_count") != len(operands))):
                raise ValueError("Incomplete graph operands")
            frame = node.context or WORLD_FRAME.to_dict()
            expressions = _graph_expressions(node.param_exprs, graph)
        inputs = [visit(operand) for operand in operands]
        source = bindings.get(key, {})
        unknown = set(source.get("untraced", ()))
        unknown.update(identities.get(key, ()))
        if isinstance(references, _CaptureReferences):
            if node is root:
                unknown.update(references.controls)
                unknown.update(result_inputs)
            if key not in bindings and any(k not in ("input_count", "tool_count") and
                    isinstance(v, (int, float, list, dict)) and not isinstance(v, bool) for k, v in params.items()):
                unknown.update(references.declared)
        for dependency in getattr(node, "_frame_inputs", ()):
            unknown.add(declare(dependency) if isinstance(dependency, dict) else dependency)
        opaque = dict(source.get("unknown_paths", {}))
        refs = dict(source.get("refs", {}))
        if (native and isinstance(references, _CaptureReferences) and not references.controls
                and len(operands) == 1 and id(operands[0]) in fixed_geometry and not unknown
                and (selection := source.get("_edge_query"))):
            path, drivers = selection
            for field in opaque:
                if field.split(".")[0] == path and drivers.issuperset(refs.get(field, ())):
                    opaque[field] = drivers
        # Modes and empty selections can change geometry without leaving any
        # numeric leaf for _bindings. Shape operands are not parameter paths.
        for path, names in refs.items():
            if path in params and not _has_numeric_leaf(params[path]):
                unknown.update(names)
        direct = dict(source.get("direct", {}))
        scales = dict(source.get("scales", {}))
        linear = dict(source.get("affines", {}))
        formulas = dict(source.get("combinations", {}))
        pattern = dict(source.get("pattern", {}))
        canonical = set()
        # The public constructor is shared. Its replay op distinguishes trimmed
        # faces so older readers cannot silently drop the trimmed boundaries.
        design_op = "make_bspline_surface_rface" if node.op == "make_trimmed_bspline_surface_rface" else node.op
        surface = design_op in _POLE_SURFACES
        symbolic_grid = {}
        for path, expr in expressions:
            from ._engine.foundation.expr import Const, Expr, Var

            source_rule = path in direct or path in scales or path in linear
            direct.pop(path, None)
            source_scale = scales.pop(path, None)
            source_affine = linear.pop(path, None)
            source_formula = formulas.pop(path, None)
            source_names = refs.pop(path, [])
            variables = list(_variables(expr))
            deps = list(dict.fromkeys(declare(p) for p in variables))
            if surface:
                symbolic_grid[path] = expr
                grid_formula = _linear(expr, prune_zero=True)
                if path not in opaque and grid_formula is not None:
                    deps = [name for name in deps if name in grid_formula[0]]
            deps.extend(name for name in source_names if name not in deps)
            if deps:
                refs[path] = deps
            if source.get("variable_direction"):
                continue
            if "pattern" in source and source_names:
                # The graph folds numeric sliders into constants, including a
                # second use of the very same slider wrapped in a Var. Only a
                # proven source formula covers both uses. Convert just the Var
                # contribution from canonical units to a coefficient per raw unit.
                pitch = pattern.pop(path, None)
                symbolic = _linear(expr)
                if (pitch is not None and symbolic is not None and pitch[0].keys() == set(deps)
                        and symbolic[0].keys() <= pitch[0].keys()):
                    terms = pitch[0].copy()
                    for name, unit in {p["name"]: p.get("unit_scale", 1) for p in variables}.items():
                        terms[name] += symbolic[0][name] * (unit - 1)
                    pattern[path] = terms, pitch[1]
                continue
            # A raw use of a wrapped slider can become a graph constant.
            # Matching the current value alone cannot prove the derivative.
            if surface and variables and not path.startswith("weights."):
                expected = source.get("grid_checks", {}).get(path)
                if expected is None:
                    # A source dependency without a proven formula may be
                    # hidden inside a graph constant. Graph-only Vars are safe.
                    if source_names or path in opaque:
                        continue
                elif grid_formula != expected:
                    continue
            elif not surface and variables and (source_affine or source_formula):
                expected = source_formula or ({source_names[0]: source_affine[0]}, source_affine[1])
                if _linear(expr) != expected:
                    continue
            # Source sliders can arrive as graph constants. Fold only when
            # there is no additional source dependency to account for.
            fold_literals = not (source_names or opaque or unknown or getattr(node, "_opaque_frame", False))
            if (2 <= len(deps) <= 16 and path not in opaque and (not source_names or source_formula is not None)
                    and (formula := grid_formula if surface else _linear(expr, fold_literals=fold_literals)) is not None):
                formulas[path] = formula
                if all("unit_scale" in p for p in variables):
                    canonical.add(path)
            if len(deps) != 1:
                continue
            weight = surface and path.startswith("weights.")
            # A raw slider can also occur inside a graph constant, e.g.
            # var("L", L) * math.sin(L). One graph Var does not prove a scale.
            if (weight or (not surface and isinstance(expr, Expr))) and (
                    path in opaque or (source_names and not source_rule)):
                continue
            if isinstance(expr, Var):
                direct[path] = expr.name
                if expr.unit is not None:
                    canonical.add(path)
            elif isinstance(expr, Expr) and expr.op in ("mul", "div"):
                left, right = expr.args
                if expr.op == "mul" and isinstance(left, Const):
                    left, right = right, left
                if (expr.op == "mul" and isinstance(left, Var) and isinstance(right, Const) and right.value == 0
                        and not source_names and path not in opaque):
                    refs.pop(path)
                    continue
                if isinstance(left, Var) and isinstance(right, Const) and right.value != 0:
                    scales[path] = dict(parameter=left.name, constant=right.value,
                                        op="divide" if expr.op == "div" else "multiply")
                    if left.unit is not None:
                        canonical.add(path)
            if path not in direct and path not in scales and variables:
                coefficients = grid_formula if surface else _linear(expr, fold_literals=fold_literals)
                if weight:
                    coefficients = _linear(expr, scale_only=True, fold_literals=fold_literals)
                    if (coefficients is None and source_scale and path in source.get("weight_projections", ())
                            and not (opaque or unknown or getattr(node, "_opaque_frame", False))):
                        coefficients = _linear(expr, scale_only=True, fold_literals=True)
                        factor = source_scale["constant"]
                        if source_scale["op"] == "divide":
                            factor = 1 / factor
                        if coefficients != ({source_scale["parameter"]: factor}, 0):
                            continue
                if (not surface and isinstance(expr, Expr) and expr.op == "sub" and all(isinstance(arg, Var) for arg in expr.args)
                        and expr.args[0].unit == expr.args[1].unit):
                    refs.pop(path)
                elif coefficients is not None and coefficients[0].get(deps[0]):
                    linear[path] = coefficients[0][deps[0]], coefficients[1]
                    if any("unit_scale" in p for p in variables):
                        canonical.add(path)
        # A container built incrementally can be imprecise in source. Drop
        # its blanket references only when the graph covers every Var and
        # there is no independent raw use of any of those inputs.
        for prefix, names in source.get("symbolic_inputs", {}).items():
            covered = {name for path in symbolic_grid if path.startswith(prefix + ".") for name in refs.get(path, ())}
            if covered.issuperset(names):
                refs.pop(prefix, None)
        # An unresolved appended grid or row can hide a raw use in a graph
        # constant even if every coordinate has its own symbolic expression.
        for path, expr in symbolic_grid.items():
            if not isinstance(expr, Expr) or path.startswith("weights.") or path not in refs:
                continue
            prefix = path.rpartition(".")[0]
            while prefix:
                if prefix in refs:
                    # The Var label can differ from its raw slider name.
                    # Keep both dependencies when the leaf replaces the grid refs.
                    refs[path] = list(dict.fromkeys([*refs[path], *refs[prefix]]))
                    scales.pop(path, None)
                    linear.pop(path, None)
                    formulas.pop(path, None)
                    break
                prefix = prefix.rpartition(".")[0]
        if surface and not _grid_matches(params, source.get("grid_checks", {}), symbolic_grid, declared):
            unknown.update(declared)
            refs.clear()
        if source.get("variable_direction"):
            coupled = list(dict.fromkeys(n for group in refs.values() for n in group))
            unknown.update(coupled)
            refs = dict.fromkeys(refs, coupled)
        for path, (terms, offset) in pattern.items():
            if len(refs[path]) > 1:
                formulas[path] = terms, offset
            elif terms.keys() == set(refs[path]):
                name = refs[path][0]
                if terms[name] == 1 and offset == 0:
                    direct[path] = name
                else:
                    linear[path] = terms[name], offset
        # If a frame or skipped operation also depends on this input,
        # the dimensions alone cannot replay it. Keep the reference.
        if unknown:
            for path, names in refs.items():
                if not unknown.isdisjoint(names):
                    direct.pop(path, None)
                    scales.pop(path, None)
                    linear.pop(path, None)
        label = sections.get(key) or aliases.get(key)
        id_source = "name" if key in aliases else "section" if label else "auto"
        stem = f"{id_source}:{aliases.get(key) or label or ''}:{design_op}"
        counts[stem] += 1
        feature_id = _text(stem if id_source == "name" else f"{stem}:{counts[stem]}")
        feature = dict(id=feature_id, id_source=id_source, op=design_op, params=params, inputs=inputs,
                       frame=_snapshot(frame, "", {}), parameter_refs={})
        # Operand expressions are represented by their own input nodes. Only
        # unresolved scalar/coordinate arguments belong to this operation.
        for path, candidates in opaque.items():
            key_name = path.split(".")[0]
            if key_name in params or (key_name == "vector" and node.op == "extrude"):
                unknown.update(candidates)
        if getattr(node, "_opaque_frame", False):
            uncertain.append((feature, declared.keys()))
        elif unknown:
            uncertain.append((feature, unknown))
        elif native and key in bindings and not refs and all(id(item) in fixed_geometry for item in operands):
            fixed_geometry.add(key)
        if refs:
            slopes = getattr(source.get("grid_checks"), "slopes", {})
            pending.append((feature, refs, direct, scales, linear, formulas, canonical, slopes))
        if label:
            feature["label"] = _text(label)
        if role := _role(node.op, operands):
            feature["role"] = role
        ids[key] = feature_id
        if isinstance(references, _CaptureReferences) and (member := getattr(node, "_pattern_member", None)):
            call, index = member
            pattern_groups[call][index] = feature
        if isinstance(references, _CaptureReferences) and (plane := getattr(node, "_workplane", None)):
            token, label = plane
            if token not in workplanes:
                workplanes[token] = dict(id=f"plane:{len(workplanes)+1}", label=label, features=[])
            workplanes[token]["features"].append(feature_id)
        nodes.append(feature)
        return feature_id

    root_id = visit(root)
    for feature, unknown in uncertain:
        if missing := sorted(unknown & declared.keys()):
            feature["untraced_parameters"] = missing
    # A later use of a shared input can supply its unit for the entire record.
    for feature, paths, identifiers, rules, linear, formulas, canonical, slopes in pending:
        refs, direct, scales, affines, combinations = _bindings(
            feature, paths, identifiers, rules, linear, formulas, canonical, declared)
        feature["parameter_refs"] = refs
        if direct:
            feature["direct_parameters"] = direct
        if scales:
            feature["parameter_scales"] = scales
        if affines:
            feature["parameter_affines"] = affines
        if combinations:
            feature["parameter_combinations"] = combinations
        for path, derivatives in slopes.items():
            if path in combinations:
                recorded = {term["parameter"]: term["scale"] for term in combinations[path]["terms"]}
            else:
                rule = affines.get(path) or scales.get(path)
                if not rule or path not in linear or rule.get("op", "multiply") != "multiply":
                    continue
                recorded = {rule["parameter"]: rule.get("scale", rule.get("constant"))}
            if recorded.keys() != derivatives.keys() or not derivatives.keys().isdisjoint(feature.get("untraced_parameters", ())):
                continue
            for name, slope in derivatives.items():
                if path not in canonical:
                    unit = declared[name].get("unit", "mm")
                    slope /= Fraction(_LENGTH_UNITS[unit])
                n, d = slope.numerator, slope.denominator
                if d & (d - 1) and max(abs(n), d) < 2**53 and float(slope) == recorded[name]:
                    exact_slopes.append(dict(node=feature["id"], path=path, parameter=name, numerator=n, denominator=d))
    record = dict(version=2, engine="Model" if native else "GraphSession", root=root_id,
                  parameters=list(declared.values()), nodes=nodes)
    if pattern_groups and len(nodes) <= 2048 and len(set(ids.values())) == len(nodes):
        rows = _pattern_rows(pattern_groups, pattern_sources, declared, references.declared)
        if rows:
            # A consumer owns its lists, including the call's direction or
            # axis and the transform frame shared with the v2 feature.
            needed = {key for row in rows for key in row["outputs"]}
            original = {}
            for node in reversed(nodes):
                if node["id"] in needed:
                    original[node["id"]] = node, _snapshot(_pattern_state(node), "", {})
                    needed.update(node["inputs"])
            references._pattern_capture = (value, record, _snapshot(rows, "", {}), original,
                                           _pattern_topology(record), _snapshot(record["parameters"], "", {}))
    if workplanes:
        references._workplane_capture = (value, record, list(workplanes.values()))
    if (exact_slopes and isinstance(references, _CaptureReferences)
            and len({node["id"] for node in nodes}) == len(nodes)):
        references._slope_capture = (value, record, exact_slopes)
    return record
