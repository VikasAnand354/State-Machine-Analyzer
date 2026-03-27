#!/usr/bin/env python3
"""
State Machine Analyzer — Orchestrator v2

Dispatches to the right static analyzer based on file extension,
merges findings into a unified JSON schema, generates harnesses.

Run:
    python analyze.py <file.py>
    python analyze.py <file.go>
    python analyze.py <file.py> --harness
    python analyze.py <file.py> --json
"""

import sys
import json
import subprocess
import argparse
from pathlib import Path


ANALYZER_DIR = Path(__file__).parent


def run_python_analyzer(script: str, filepath: str) -> dict:
    try:
        result = subprocess.run(
            [sys.executable, str(ANALYZER_DIR / script), filepath, '--json'],
            capture_output=True, text=True, timeout=30
        )
        if result.stdout.strip():
            return json.loads(result.stdout)
        return {'error': result.stderr or 'No output'}
    except Exception as e:
        return {'error': str(e)}


def run_go_analyzer(filepath: str) -> dict:
    binary = ANALYZER_DIR / 'go_analyzer'
    if not binary.exists():
        return {
            'error': 'go_analyzer binary not found. Build it with: cd analyzers && go build -o go_analyzer go_analyzer.go',
            '_analyzer_failed': True,
            'total_hazards': 0,
        }
    try:
        result = subprocess.run(
            [str(binary), filepath, '--json'],
            capture_output=True, text=True, timeout=30
        )
        if result.returncode != 0 and not result.stdout.strip():
            # Binary exists but failed to run (e.g. wrong architecture, permissions)
            err = result.stderr.strip() or f'Binary exited with code {result.returncode}'
            return {
                'error': f'go_analyzer failed to execute: {err}. Rebuild with: cd analyzers && go build -o go_analyzer go_analyzer.go',
                '_analyzer_failed': True,
                'total_hazards': 0,
            }
        if result.stdout.strip():
            return json.loads(result.stdout)
        return {'error': result.stderr or 'No output', '_analyzer_failed': True, 'total_hazards': 0}
    except Exception as e:
        return {'error': str(e), '_analyzer_failed': True, 'total_hazards': 0}


def run_harness_gen(hazard_id: str, **kwargs) -> str:
    cmd = [sys.executable, str(ANALYZER_DIR / 'harness_gen.py'), '--hazard', hazard_id]
    for k, v in kwargs.items():
        cmd += [f'--{k.replace("_","-")}', str(v)]
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        return result.stdout
    except Exception as e:
        return f'# Harness generation failed: {e}\n'


def confidence_tier(score: float) -> str:
    if score >= 0.8:  return 'HIGH'
    if score >= 0.5:  return 'MEDIUM'
    if score >= 0.2:  return 'LOW'
    return 'SPECULATIVE'


def make_hazard(hazard_id, name, severity, source, method, confidence, rationale, **extra):
    tier = confidence_tier(confidence)
    h = {
        'hazard_id': hazard_id,
        'hazard_name': name,
        'severity': severity,
        'source': source,
        'analysis_method': method,
        'confidence_score': round(confidence, 2),
        'confidence_tier': tier,
        'confidence_rationale': rationale,
    }
    h.update(extra)
    return h


def analyze(filepath: str, generate_harnesses: bool = False) -> dict:
    ext = Path(filepath).suffix.lower()
    all_hazards = []
    meta = {}

    # ── Python ──────────────────────────────────────────────────────────────
    if ext == '.py':
        print('[1/3] Running Python lock graph analyzer...', file=sys.stderr)
        lg = run_python_analyzer('lock_graph.py', filepath)

        print('[2/3] Running Python race condition detector...', file=sys.stderr)
        rd = run_python_analyzer('race_detector.py', filepath)

        print('[3/3] Assembling report...', file=sys.stderr)

        if lg.get('error'):
            print(f'[!] lock_graph.py: {lg["error"]}', file=sys.stderr)
        if rd.get('error'):
            print(f'[!] race_detector.py: {rd["error"]}', file=sys.stderr)
        if lg.get('error') or rd.get('error'):
            print('[!] Static analysis incomplete — file may have syntax errors.', file=sys.stderr)

        for c in lg.get('cycles', []):
            all_hazards.append(make_hazard(
                'H12', 'Lock Graph Cycle (Deadlock)', 'CRITICAL',
                'lock_graph.py (Python AST + DFS)',
                'Python ast module → directed lock graph → DFS cycle detection',
                c.get('confidence', 0.90), c.get('confidence_rationale', ''),
                cycle=c['cycle'], evidence=c['evidence'],
            ))

        for h in rd.get('hazards', []):
            all_hazards.append(make_hazard(
                'H3', 'Unguarded Shared Mutation', h.get('severity', 'CRITICAL'),
                'race_detector.py (Python AST)',
                'Python ast module → module-level var tracking → lock context check',
                h.get('confidence', 0.85), h.get('confidence_rationale', ''),
                variable=h.get('variable'), line=h.get('line'),
                function=h.get('function'), operation=h.get('operation'),
            ))

        parse_error = lg.get('error') or rd.get('error')
        meta = {
            'static_analysis_method': (
                'Python AST (ast module) + directed graph DFS'
                if not parse_error
                else f'FAILED — {parse_error}'
            ),
            'lock_graph': {
                'locks_found': lg.get('lock_variables_detected', []),
                'cycles': lg.get('cycles_detected', 0),
                'edges': len(lg.get('lock_graph_edges', [])),
            },
            'race_detector': {
                'concurrency_signals': rd.get('concurrency_signals', []),
                'mutations_total': rd.get('total_mutations', 0),
                'mutations_unguarded': rd.get('unguarded_mutations', 0),
            },
        }

    # ── Go ───────────────────────────────────────────────────────────────────
    elif ext == '.go':
        print('[1/2] Running Go static analyzer (go/ast + DFS)...', file=sys.stderr)
        gr = run_go_analyzer(filepath)
        print('[2/2] Assembling report...', file=sys.stderr)

        if gr.get('_analyzer_failed'):
            print(f'[!] Go static analyzer unavailable: {gr["error"]}', file=sys.stderr)
            print('[!] Findings below are from LLM reasoning only.', file=sys.stderr)

        for c in gr.get('cycles', []):
            all_hazards.append(make_hazard(
                'H12', 'Lock Graph Cycle (Deadlock)', 'CRITICAL',
                'go_analyzer (go/ast + go/parser + DFS)',
                'Go go/ast parser → directed lock graph → DFS cycle detection',
                c.get('confidence', 0.90), c.get('confidence_rationale', ''),
                cycle=c['cycle'], evidence=c['evidence'],
            ))

        for m in gr.get('unguarded_mutations', []):
            all_hazards.append(make_hazard(
                'H3', 'Unguarded Shared Mutation', m.get('severity', 'CRITICAL'),
                'go_analyzer (go/ast)',
                'Go go/ast parser → package-level var tracking → goroutine context check',
                m.get('confidence', 0.82), m.get('confidence_rationale', ''),
                variable=m.get('variable'), line=m.get('line'),
                function=m.get('function'),
            ))

        for l in gr.get('goroutine_leaks', []):
            all_hazards.append(make_hazard(
                'H10', 'Zombie Goroutine / Resource Leak', l.get('severity', 'WARNING'),
                'go_analyzer (go/ast)',
                'Go go/ast: goroutine literal with channel send and no select/timeout',
                l.get('confidence', 0.72), l.get('confidence_rationale', ''),
                line=l.get('line'), function=l.get('function'), reason=l.get('reason'),
            ))

        for w in gr.get('waitgroup_issues', []):
            all_hazards.append(make_hazard(
                'H10', 'WaitGroup Add/Done Mismatch', w.get('severity', 'WARNING'),
                'go_analyzer (go/ast)',
                'Go go/ast: WaitGroup.Add() and Done() call count mismatch',
                w.get('confidence', 0.65), w.get('confidence_rationale', ''),
                function=w.get('function'), reason=w.get('issue'),
            ))

        meta = {
            'static_analysis_method': (
                'Go AST (go/ast + go/parser) + directed graph DFS'
                if not gr.get('_analyzer_failed')
                else f'FAILED — {gr.get("error", "unknown error")} — LLM reasoning only'
            ),
            'go_analyzer': {
                'goroutines_detected': gr.get('goroutines_detected', 0),
                'lock_vars': gr.get('lock_variables_detected', []),
                'cycles': gr.get('cycles_detected', 0),
                'goroutine_leaks': len(gr.get('goroutine_leaks', [])),
                'unguarded_mutations': len(gr.get('unguarded_mutations', [])),
            },
        }

    # ── Unsupported language ─────────────────────────────────────────────────
    else:
        lang = ext.lstrip('.').upper() or 'unknown'
        print(f'[!] No static analyzer for {lang} — LLM reasoning only.', file=sys.stderr)
        meta = {
            'static_analysis_method': f'None (static analyzers not yet available for {lang})',
            'note': 'LLM reasoning phase in skill will handle hazard detection for this language.',
        }

    # ── Harness generation ───────────────────────────────────────────────────
    harnesses = {}
    if generate_harnesses:
        for h in all_hazards:
            if h['confidence_score'] >= 0.5:
                hid = h['hazard_id']
                if hid == 'H3' and 'H3' not in harnesses:
                    harnesses['H3'] = run_harness_gen('H3', var=h.get('variable', 'counter'))
                elif hid == 'H12' and 'H12' not in harnesses:
                    cycle = h.get('cycle', [])
                    if len(cycle) >= 2:
                        harnesses['H12'] = run_harness_gen('H2', lock_a=cycle[0], lock_b=cycle[1])

    # ── Summary ──────────────────────────────────────────────────────────────
    critical  = [h for h in all_hazards if h['severity'] == 'CRITICAL']
    high_conf = [h for h in all_hazards if h['confidence_score'] >= 0.8]

    return {
        'file': filepath,
        'language': ext.lstrip('.').upper(),
        'summary': {
            'total_hazards': len(all_hazards),
            'critical': len(critical),
            'high_confidence': len(high_conf),
            'lock_cycles_detected': meta.get('lock_graph', meta.get('go_analyzer', {})).get('cycles', 0),
            'unguarded_mutations': (
                meta.get('race_detector', {}).get('mutations_unguarded', 0)
                or meta.get('go_analyzer', {}).get('unguarded_mutations', 0)
            ),
            'static_analysis_method': meta.get('static_analysis_method', 'none'),
        },
        'static_analysis': meta,
        'hazards': all_hazards,
        'harnesses': harnesses,
    }


def print_human_report(r: dict):
    s = r['summary']
    print(f"\n{'='*65}")
    print(f"State Machine Analyzer — {r['file']}  [{r['language']}]")
    print(f"Method: {r['static_analysis'].get('static_analysis_method', 'unknown')}")
    print(f"{'='*65}")
    print(f"\nSummary: {s['total_hazards']} hazard(s) — "
          f"{s['critical']} critical, {s['high_confidence']} high-confidence")

    if not r['hazards']:
        print('\n✅ No hazards detected by static analysis.')
        print('   Run LLM reasoning phase for structural/semantic analysis.')
    else:
        print(f"\n{'─'*65}")
        for h in r['hazards']:
            icon = '🔴' if h['severity'] == 'CRITICAL' else '⚠️ '
            print(f"\n{icon} {h['severity']} | {h['hazard_id']} — {h['hazard_name']}")
            print(f"   Source: {h['source']}")
            print(f"   Confidence: {h['confidence_score']:.2f} ({h['confidence_tier']})")
            if h.get('line'):
                print(f"   Location: line {h['line']} in {h.get('function','?')}()")
            if h.get('variable'):
                print(f"   Variable: {h['variable']}" + (f" | Op: {h['operation']}" if h.get('operation') else ''))
            if h.get('reason'):
                print(f"   Reason: {h['reason']}")
            if h.get('cycle'):
                print(f"   Cycle: {' → '.join(h['cycle'])}")
                for ev in h.get('evidence', []):
                    print(f"   ↳ {ev['function']}(): holds '{ev['holds']}' "
                          f"(line {ev['line_held']}), acquires '{ev['acquires']}' "
                          f"(line {ev['line_acquired']})")
            print(f"   Rationale: {h.get('confidence_rationale','')}")

    if r['harnesses']:
        print(f"\n{'─'*65}")
        print(f"Deterministic harnesses generated:")
        for hid, code in r['harnesses'].items():
            fname = f'test_{hid.lower()}_harness.py'
            Path(fname).write_text(code)
            print(f"  {hid} → {fname}   (run: python -m pytest {fname} -v)")
    print()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='State Machine Analyzer orchestrator')
    parser.add_argument('file', help='File to analyze (.py or .go)')
    parser.add_argument('--harness', action='store_true', help='Generate test harnesses')
    parser.add_argument('--json', action='store_true', help='JSON output')
    args = parser.parse_args()

    if not Path(args.file).exists():
        print(f'Error: not found: {args.file}', file=sys.stderr)
        sys.exit(1)

    results = analyze(args.file, generate_harnesses=args.harness)

    if args.json:
        print(json.dumps(results, indent=2))
    else:
        print_human_report(results)

    sys.exit(1 if results['summary']['total_hazards'] > 0 else 0)
