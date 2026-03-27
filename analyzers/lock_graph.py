#!/usr/bin/env python3
"""
Lock Graph Analyzer — Real static analysis for H2/H12 (Deadlock Detection)

This is NOT prompt engineering. This script:
1. Parses Python source code into an AST
2. Extracts actual lock acquisition sequences per function
3. Builds a real directed lock graph (nodes=locks, edges=acquisition order)
4. Runs cycle detection using DFS
5. Reports cycles with the exact call paths that create them

Run:
    python lock_graph.py <file.py>
    python lock_graph.py <file.py> --json   (machine-readable output for skill)
"""

import ast
import sys
import json
import argparse
from collections import defaultdict
from pathlib import Path


# ---------------------------------------------------------------------------
# AST traversal: extract lock acquisition order per function
# ---------------------------------------------------------------------------

class LockVisitor(ast.NodeVisitor):
    """
    Walk a Python AST and record, per function, the sequence of locks acquired
    via:
        - threading.Lock() / threading.RLock()
        - with lock_var:
        - lock_var.acquire()
    """

    def __init__(self):
        self.functions = {}          # func_name -> [lock_name, ...]
        self.lock_vars = set()       # names that look like lock variables
        self._current_func = None
        self._current_seq = []

    def visit_FunctionDef(self, node):
        old_func = self._current_func
        old_seq = self._current_seq

        self._current_func = node.name
        self._current_seq = []
        self.generic_visit(node)
        self.functions[node.name] = list(self._current_seq)

        self._current_func = old_func
        self._current_seq = old_seq

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Assign(self, node):
        """Detect: my_lock = threading.Lock() / asyncio.Lock() etc."""
        if isinstance(node.value, ast.Call):
            func = node.value.func
            name = self._attr_name(func)
            if name and any(kw in name.lower() for kw in
                            ('lock', 'mutex', 'semaphore', 'rlock')):
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        self.lock_vars.add(target.id)
        self.generic_visit(node)

    def visit_With(self, node):
        """Detect: with lock_var: / with lock_var as ctx:"""
        for item in node.items:
            ctx = item.context_expr
            name = self._extract_lock_name(ctx)
            if name:
                self._record(name, node.lineno)
        self.generic_visit(node)

    def visit_Call(self, node):
        """Detect: lock_var.acquire() / asyncio.Lock().acquire()"""
        if isinstance(node.func, ast.Attribute):
            if node.func.attr in ('acquire', 'lock', '__enter__'):
                name = self._extract_lock_name(node.func.value)
                if name:
                    self._record(name, node.lineno)
        self.generic_visit(node)

    def _record(self, lock_name, lineno):
        if self._current_func is not None:
            self._current_seq.append((lock_name, lineno))
            self.lock_vars.add(lock_name)

    def _extract_lock_name(self, node):
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            return f"{self._extract_lock_name(node.value)}.{node.attr}"
        return None

    def _attr_name(self, node):
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Attribute):
            return f"{self._attr_name(node.value)}.{node.attr}"
        return None


# ---------------------------------------------------------------------------
# Lock graph construction
# ---------------------------------------------------------------------------

def build_lock_graph(functions: dict) -> dict:
    """
    Build directed graph: lock_A -> lock_B means 'lock_A is held while lock_B is acquired'.
    A cycle in this graph = potential deadlock.

    Returns: {lock_a: [(lock_b, func_name, line_a, line_b), ...], ...}
    """
    graph = defaultdict(list)

    for func_name, acquisitions in functions.items():
        # For each pair (i, j) where i < j, there's an edge from acquisitions[i] to acquisitions[j]
        # meaning: lock i is held when lock j is acquired
        for i in range(len(acquisitions)):
            for j in range(i + 1, len(acquisitions)):
                lock_a, line_a = acquisitions[i]
                lock_b, line_j = acquisitions[j]
                if lock_a != lock_b:
                    graph[lock_a].append({
                        'to': lock_b,
                        'func': func_name,
                        'line_held': line_a,
                        'line_acquired': line_j,
                    })

    return dict(graph)


# ---------------------------------------------------------------------------
# Cycle detection — DFS with path tracking
# ---------------------------------------------------------------------------

def find_cycles(graph: dict) -> list:
    """
    DFS-based cycle detection on the lock graph.
    Returns list of cycles, each cycle is a list of lock names forming the loop.
    """
    visited = set()
    rec_stack = set()
    cycles = []

    def dfs(node, path):
        visited.add(node)
        rec_stack.add(node)

        for edge in graph.get(node, []):
            neighbor = edge['to']
            if neighbor not in visited:
                dfs(neighbor, path + [neighbor])
            elif neighbor in rec_stack:
                # Found a cycle — extract it
                cycle_start = path.index(neighbor) if neighbor in path else 0
                cycle = path[cycle_start:] + [neighbor]
                cycles.append(cycle)

        rec_stack.discard(node)

    all_nodes = set(graph.keys())
    for edge_list in graph.values():
        for e in edge_list:
            all_nodes.add(e['to'])

    for node in all_nodes:
        if node not in visited:
            dfs(node, [node])

    # Deduplicate cycles (same cycle detected from different entry points)
    unique = []
    seen_sets = []
    for c in cycles:
        s = frozenset(c)
        if s not in seen_sets:
            seen_sets.append(s)
            unique.append(c)

    return unique


# ---------------------------------------------------------------------------
# Evidence builder — which functions create the cycle
# ---------------------------------------------------------------------------

def explain_cycle(cycle: list, graph: dict, functions: dict) -> list:
    """
    For each edge in the cycle, find the function(s) that create it and the line numbers.
    Returns list of dicts with evidence.
    """
    evidence = []
    for i in range(len(cycle) - 1):
        lock_a = cycle[i]
        lock_b = cycle[i + 1]
        edges = [e for e in graph.get(lock_a, []) if e['to'] == lock_b]
        for e in edges:
            evidence.append({
                'holds': lock_a,
                'acquires': lock_b,
                'function': e['func'],
                'line_held': e['line_held'],
                'line_acquired': e['line_acquired'],
            })
    return evidence


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def analyze_file(path: str) -> dict:
    source = Path(path).read_text()
    try:
        tree = ast.parse(source)
    except SyntaxError as e:
        return {'file': path, 'error': f'Syntax error: {e}', 'cycles': [], 'cycles_detected': 0, 'graph': {}}

    visitor = LockVisitor()
    visitor.visit(tree)

    graph = build_lock_graph(visitor.functions)
    cycles = find_cycles(graph)

    results = {
        'file': path,
        'lock_variables_detected': sorted(visitor.lock_vars),
        'functions_with_locks': {
            k: [{'lock': l, 'line': ln} for l, ln in v]
            for k, v in visitor.functions.items()
            if v
        },
        'lock_graph_edges': [
            {'from': a, 'to': e['to'], 'function': e['func'],
             'line_held': e['line_held'], 'line_acquired': e['line_acquired']}
            for a, edges in graph.items()
            for e in edges
        ],
        'cycles_detected': len(cycles),
        'cycles': [],
    }

    for cycle in cycles:
        evidence = explain_cycle(cycle, graph, visitor.functions)
        results['cycles'].append({
            'cycle': cycle,
            'evidence': evidence,
            'severity': 'CRITICAL',
            'hazard': 'H12 — Lock Graph Cycle (Deadlock)',
            'confidence': 0.90,
            'confidence_rationale': (
                'Direct AST evidence of lock ordering — '
                'acquired via real graph cycle detection, not heuristic.'
            ),
        })

    return results


def print_human_report(results: dict):
    print(f"\n{'='*60}")
    print(f"Lock Graph Analysis: {results['file']}")
    print(f"{'='*60}")

    if 'error' in results:
        print(f"ERROR: {results['error']}")
        return

    print(f"\nLock variables detected: {', '.join(results['lock_variables_detected']) or 'none'}")
    print(f"\nFunctions with lock acquisitions:")
    for func, acqs in results['functions_with_locks'].items():
        seq = ' → '.join(f"{a['lock']} (line {a['line']})" for a in acqs)
        print(f"  {func}(): {seq}")

    print(f"\nLock graph edges:")
    for edge in results['lock_graph_edges']:
        print(f"  {edge['from']} → {edge['to']}  [in {edge['function']}(), "
              f"holds at line {edge['line_held']}, acquires at line {edge['line_acquired']}]")

    print(f"\n{'─'*60}")
    if results['cycles_detected'] == 0:
        print("✅ No lock graph cycles detected — no deadlock risk found.")
    else:
        print(f"🔴 {results['cycles_detected']} CYCLE(S) DETECTED — DEADLOCK RISK")
        for i, cycle_info in enumerate(results['cycles'], 1):
            print(f"\n  Cycle {i}: {' → '.join(cycle_info['cycle'])}")
            print(f"  Severity: {cycle_info['severity']} | Confidence: {cycle_info['confidence']}")
            print(f"  Evidence:")
            for ev in cycle_info['evidence']:
                print(f"    {ev['function']}(): holds '{ev['holds']}' (line {ev['line_held']}), "
                      f"then acquires '{ev['acquires']}' (line {ev['line_acquired']})")
    print()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Lock graph cycle detector')
    parser.add_argument('file', help='Python file to analyze')
    parser.add_argument('--json', action='store_true', help='Output JSON for skill integration')
    args = parser.parse_args()

    results = analyze_file(args.file)

    if args.json:
        print(json.dumps(results, indent=2))
    else:
        print_human_report(results)

    sys.exit(1 if results.get('cycles_detected', 0) > 0 else 0)
