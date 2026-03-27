#!/usr/bin/env python3
"""
Race Condition Detector — Real static analysis for H3 (Unguarded Shared Mutation)

This script:
1. Parses Python source into an AST
2. Identifies all variables/attributes that are shared across threads/coroutines
3. Detects write operations to shared state
4. Checks whether those writes are protected by a lock/mutex
5. Reports unguarded mutations with file + line number

Run:
    python race_detector.py <file.py>
    python race_detector.py <file.py> --json
"""

import ast
import sys
import json
import argparse
from collections import defaultdict
from pathlib import Path


# ---------------------------------------------------------------------------
# Identify shared state: anything assigned at module/class scope
# or passed to Thread(target=...) that is mutated
# ---------------------------------------------------------------------------

class SharedStateDetector(ast.NodeVisitor):
    """
    Two passes:
    Pass 1: find all names that are passed into multiple threads/coroutines
    Pass 2: find all mutations of those names outside a lock context
    """

    def __init__(self):
        self.thread_targets = []        # functions used as thread targets
        self.module_level_vars = set()  # names assigned at module scope
        self.class_vars = set()         # class-level attributes
        self.mutations = []             # (name, lineno, func, is_protected)
        self._in_lock_context = 0       # depth counter for with lock: blocks
        self._current_func = None
        self._lock_vars = set()

    # ------------------------------------------------------------------
    # Pass 1: find thread targets and lock variables
    # ------------------------------------------------------------------

    def visit_Module(self, node):
        # Collect module-level assignments
        for child in node.body:
            if isinstance(child, ast.Assign):
                for target in child.targets:
                    if isinstance(target, ast.Name):
                        self.module_level_vars.add(target.id)
            if isinstance(child, ast.AugAssign):
                if isinstance(child.target, ast.Name):
                    self.module_level_vars.add(child.target.id)
        self.generic_visit(node)

    def _detect_lock_vars(self, node):
        """Detect lock variable assignments: my_lock = threading.Lock() etc."""
        if isinstance(node.value, ast.Call):
            func = node.value.func
            name = self._attr_name(func)
            if name and any(kw in name.lower() for kw in
                            ('lock', 'mutex', 'semaphore', 'rlock', 'event', 'condition')):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        self._lock_vars.add(target.id)

    _MUTATING_METHODS = frozenset({
        'append', 'extend', 'insert', 'remove', 'pop', 'clear',
        'update', 'setdefault', 'add', 'discard', 'put', 'put_nowait',
    })

    def visit_Call(self, node):
        """Detect Thread(target=func) patterns and mutating method calls on shared objects."""
        func_name = self._attr_name(node.func)
        if func_name and any(t in func_name for t in
                             ('Thread', 'Process', 'create_task', 'ensure_future',
                              'submit', 'apply_async', 'spawn')):
            for kw in node.keywords:
                if kw.arg == 'target' and isinstance(kw.value, ast.Name):
                    self.thread_targets.append(kw.value.id)

        # Detect: shared_list.append(x), shared_dict.update(...), etc.
        if (self._current_func is not None
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in self._MUTATING_METHODS):
            container = self._extract_name(node.func.value)
            if container and container in self.module_level_vars and container not in self._lock_vars:
                self.mutations.append({
                    'name': container,
                    'line': node.lineno,
                    'operation': f'method call (.{node.func.attr}())',
                    'function': self._current_func,
                    'protected': self._in_lock_context > 0,
                })

        self.generic_visit(node)

    # ------------------------------------------------------------------
    # Pass 2: find mutations, track lock context
    # ------------------------------------------------------------------

    def visit_FunctionDef(self, node):
        old = self._current_func
        self._current_func = node.name
        self.generic_visit(node)
        self._current_func = old

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_With(self, node):
        """Track whether we're inside a lock context manager"""
        is_lock_ctx = False
        for item in node.items:
            ctx_name = self._extract_name(item.context_expr)
            if ctx_name and (ctx_name in self._lock_vars or
                             any(kw in ctx_name.lower() for kw in ('lock', 'mutex', 'sem'))):
                is_lock_ctx = True

        if is_lock_ctx:
            self._in_lock_context += 1
            self.generic_visit(node)
            self._in_lock_context -= 1
        else:
            self.generic_visit(node)

    def visit_AugAssign(self, node):
        """Detect: counter += 1  and  accounts[key] -= amount"""
        if self._current_func is None:
            self.generic_visit(node)
            return
        name = self._extract_name(node.target)
        if name and name in self.module_level_vars:
            self.mutations.append({
                'name': name,
                'line': node.lineno,
                'operation': 'augmented assignment (+=, -=, etc.)',
                'function': self._current_func,
                'protected': self._in_lock_context > 0,
            })
        elif isinstance(node.target, ast.Subscript):
            container = self._extract_name(node.target.value)
            if container and container in self.module_level_vars and container not in self._lock_vars:
                self.mutations.append({
                    'name': container,
                    'line': node.lineno,
                    'operation': 'subscript augmented assignment ([key] +=/-=)',
                    'function': self._current_func,
                    'protected': self._in_lock_context > 0,
                })
        self.generic_visit(node)

    def visit_Assign(self, node):
        """Detect writes to module-level vars inside functions.
        Module-level plain assignments are initializations before threads start — skip them.
        Also detects: accounts[key] = value (subscript assignment to shared container).
        """
        self._detect_lock_vars(node)  # always collect lock vars regardless of scope
        if self._current_func is None:
            self.generic_visit(node)
            return
        for target in node.targets:
            name = self._extract_name(target)
            if name and name in self.module_level_vars and name not in self._lock_vars:
                self.mutations.append({
                    'name': name,
                    'line': node.lineno,
                    'operation': 'assignment',
                    'function': self._current_func,
                    'protected': self._in_lock_context > 0,
                })
            elif isinstance(target, ast.Subscript):
                container = self._extract_name(target.value)
                if container and container in self.module_level_vars and container not in self._lock_vars:
                    self.mutations.append({
                        'name': container,
                        'line': node.lineno,
                        'operation': 'subscript assignment ([key] = value)',
                        'function': self._current_func,
                        'protected': self._in_lock_context > 0,
                    })
        self.generic_visit(node)

    def _extract_name(self, node):
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            return f"{self._extract_name(node.value)}.{node.attr}"
        return None

    def _attr_name(self, node):
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            return f"{self._attr_name(node.value)}.{node.attr}"
        return None


# ---------------------------------------------------------------------------
# Thread-safety checker: look for concurrent access patterns
# ---------------------------------------------------------------------------

class ConcurrencyDetector(ast.NodeVisitor):
    """
    Detect whether the file uses concurrency primitives at all.
    If it does, shared mutations become H3 candidates.
    """
    CONCURRENCY_SIGNALS = {
        'threading', 'Thread', 'multiprocessing', 'Process',
        'asyncio', 'async', 'await', 'goroutine',
        'concurrent', 'futures', 'pool',
    }

    def __init__(self):
        self.signals_found = []

    def visit_Import(self, node):
        for alias in node.names:
            if any(s in alias.name for s in self.CONCURRENCY_SIGNALS):
                self.signals_found.append(alias.name)
        self.generic_visit(node)

    def visit_ImportFrom(self, node):
        if node.module and any(s in node.module for s in self.CONCURRENCY_SIGNALS):
            self.signals_found.append(node.module)
        self.generic_visit(node)

    def visit_AsyncFunctionDef(self, node):
        self.signals_found.append(f'async def {node.name}')
        self.generic_visit(node)


# ---------------------------------------------------------------------------
# Main analysis
# ---------------------------------------------------------------------------

def analyze_file(path: str) -> dict:
    source = Path(path).read_text()
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        return {'file': path, 'error': str(e), 'hazards': [], 'total_mutations': 0, 'unguarded_mutations': 0}

    # Check concurrency signals
    concurrency = ConcurrencyDetector()
    concurrency.visit(tree)

    # Detect shared state mutations
    detector = SharedStateDetector()
    detector.visit(tree)

    hazards = []
    unguarded = [m for m in detector.mutations if not m['protected']]

    for mutation in unguarded:
        # Only flag if concurrency primitives exist in the file
        if concurrency.signals_found:
            hazards.append({
                'hazard': 'H3 — Unguarded Shared Mutation',
                'severity': 'CRITICAL',
                'variable': mutation['name'],
                'line': mutation['line'],
                'operation': mutation['operation'],
                'function': mutation['function'] or '<module level>',
                'confidence': 0.85,
                'confidence_rationale': (
                    f"Direct AST evidence: '{mutation['name']}' is a module-level "
                    f"variable mutated via {mutation['operation']} inside "
                    f"'{mutation['function']}' without a detected lock context. "
                    f"Concurrency confirmed: {concurrency.signals_found[:2]}."
                ),
                'protected': False,
            })

    return {
        'file': path,
        'concurrency_signals': concurrency.signals_found,
        'module_level_vars': sorted(detector.module_level_vars),
        'lock_vars_detected': sorted(detector._lock_vars),
        'total_mutations': len(detector.mutations),
        'unguarded_mutations': len(unguarded),
        'protected_mutations': len([m for m in detector.mutations if m['protected']]),
        'hazards': hazards,
    }


def print_human_report(results: dict):
    print(f"\n{'='*60}")
    print(f"Race Condition Analysis: {results['file']}")
    print(f"{'='*60}")

    if 'error' in results:
        print(f"ERROR: {results['error']}")
        return

    if results['concurrency_signals']:
        print(f"\nConcurrency detected: {', '.join(results['concurrency_signals'][:5])}")
    else:
        print("\nNo concurrency signals found — H3 analysis skipped.")
        return

    print(f"Module-level variables: {', '.join(results['module_level_vars']) or 'none'}")
    print(f"Lock variables: {', '.join(results['lock_vars_detected']) or 'none'}")
    print(f"Total mutations: {results['total_mutations']} "
          f"({results['protected_mutations']} protected, "
          f"{results['unguarded_mutations']} unguarded)")

    print(f"\n{'─'*60}")
    if not results['hazards']:
        print("✅ No unguarded shared mutations detected.")
    else:
        print(f"🔴 {len(results['hazards'])} UNGUARDED MUTATION(S) DETECTED")
        for h in results['hazards']:
            print(f"\n  H3 | CRITICAL | Confidence: {h['confidence']}")
            print(f"  Variable: {h['variable']} | Line: {h['line']}")
            print(f"  Operation: {h['operation']} in {h['function']}()")
            print(f"  Rationale: {h['confidence_rationale']}")
    print()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Race condition detector')
    parser.add_argument('file', help='Python file to analyze')
    parser.add_argument('--json', action='store_true', help='Output JSON')
    args = parser.parse_args()

    results = analyze_file(args.file)

    if args.json:
        print(json.dumps(results, indent=2))
    else:
        print_human_report(results)

    sys.exit(1 if results.get('hazards') else 0)
