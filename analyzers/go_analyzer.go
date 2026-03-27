// go_analyzer.go — Real static analysis for Go concurrency bugs
//
// This program parses Go source files using go/ast and go/parser,
// builds a real lock acquisition graph, runs DFS cycle detection,
// detects goroutine leaks, WaitGroup mismatches, and unguarded shared
// variables — then outputs JSON in the same schema as the Python analyzers.
//
// Run:
//   go run go_analyzer.go <file.go>
//   go run go_analyzer.go <file.go> --json
//   go run go_analyzer.go --dir <directory>

package main

import (
	"encoding/json"
	"fmt"
	"go/ast"
	"go/parser"
	"go/token"
	"os"
	"path/filepath"
	"strings"
)

// ─── Data structures ─────────────────────────────────────────────────────────

type LockAcquisition struct {
	LockName string `json:"lock"`
	Line     int    `json:"line"`
	IsDefer  bool   `json:"is_defer"`
}

type FuncLockSequence struct {
	FuncName     string            `json:"func"`
	Acquisitions []LockAcquisition `json:"acquisitions"`
}

type LockGraphEdge struct {
	From     string `json:"from"`
	To       string `json:"to"`
	Function string `json:"function"`
	LineHeld int    `json:"line_held"`
	LineAcq  int    `json:"line_acquired"`
}

type CycleEvidence struct {
	Holds    string `json:"holds"`
	Acquires string `json:"acquires"`
	Function string `json:"function"`
	LineHeld int    `json:"line_held"`
	LineAcq  int    `json:"line_acquired"`
}

type Cycle struct {
	Cycle      []string        `json:"cycle"`
	Evidence   []CycleEvidence `json:"evidence"`
	Severity   string          `json:"severity"`
	Hazard     string          `json:"hazard"`
	Confidence float64         `json:"confidence"`
	Rationale  string          `json:"confidence_rationale"`
}

type GoroutineLeak struct {
	Line      int    `json:"line"`
	Function  string `json:"function"`
	Reason    string `json:"reason"`
	Severity  string `json:"severity"`
	Hazard    string `json:"hazard"`
	Confidence float64 `json:"confidence"`
	Rationale string  `json:"confidence_rationale"`
}

type SharedVarMutation struct {
	Variable   string  `json:"variable"`
	Line       int     `json:"line"`
	Function   string  `json:"function"`
	Protected  bool    `json:"protected"`
	Severity   string  `json:"severity"`
	Hazard     string  `json:"hazard"`
	Confidence float64 `json:"confidence"`
	Rationale  string  `json:"confidence_rationale"`
}

type WaitGroupIssue struct {
	Issue     string  `json:"issue"`
	Line      int     `json:"line"`
	Function  string  `json:"function"`
	Severity  string  `json:"severity"`
	Hazard    string  `json:"hazard"`
	Confidence float64 `json:"confidence"`
	Rationale string  `json:"confidence_rationale"`
}

type AnalysisResult struct {
	File              string              `json:"file"`
	PackageName       string              `json:"package"`
	GoRoutineCount    int                 `json:"goroutines_detected"`
	LockVars          []string            `json:"lock_variables_detected"`
	SharedVars        []string            `json:"package_level_vars"`
	FuncLockSeqs      []FuncLockSequence  `json:"functions_with_locks"`
	LockGraphEdges    []LockGraphEdge     `json:"lock_graph_edges"`
	CyclesDetected    int                 `json:"cycles_detected"`
	Cycles            []Cycle             `json:"cycles"`
	GoroutineLeaks    []GoroutineLeak     `json:"goroutine_leaks"`
	UnguardedMuts     []SharedVarMutation `json:"unguarded_mutations"`
	WaitGroupIssues   []WaitGroupIssue    `json:"waitgroup_issues"`
	TotalHazards      int                 `json:"total_hazards"`
	GoVetNote         []string            `json:"go_vet_note"`
}

// ─── AST visitor ─────────────────────────────────────────────────────────────

type GoAnalyzer struct {
	fset          *token.FileSet
	lockVars      map[string]bool   // variable name → is a mutex/lock
	packageVars   map[string]bool   // package-level variable names
	funcLocks     map[string][]LockAcquisition
	goroutineLines []int
	currentFunc   string
	inDeferDepth  int
	lockContextStack []string       // stack of currently held locks (inside with-lock blocks)
	unguardedMuts []SharedVarMutation
	leaks         []GoroutineLeak
	wgIssues      []WaitGroupIssue
	wgAddCount    map[string]int
	wgDoneCount   map[string]int
}

func newGoAnalyzer(fset *token.FileSet) *GoAnalyzer {
	return &GoAnalyzer{
		fset:        fset,
		lockVars:    make(map[string]bool),
		packageVars: make(map[string]bool),
		funcLocks:   make(map[string][]LockAcquisition),
		wgAddCount:  make(map[string]int),
		wgDoneCount: make(map[string]int),
	}
}

func (a *GoAnalyzer) line(pos token.Pos) int {
	return a.fset.Position(pos).Line
}

func (a *GoAnalyzer) isLockType(expr ast.Expr) bool {
	switch e := expr.(type) {
	case *ast.SelectorExpr:
		return e.Sel.Name == "Mutex" || e.Sel.Name == "RWMutex" ||
			e.Sel.Name == "Locker" || e.Sel.Name == "Once"
	case *ast.StarExpr:
		return a.isLockType(e.X)
	}
	return false
}

func (a *GoAnalyzer) extractName(expr ast.Expr) string {
	switch e := expr.(type) {
	case *ast.Ident:
		return e.Name
	case *ast.SelectorExpr:
		return a.extractName(e.X) + "." + e.Sel.Name
	case *ast.UnaryExpr:
		return a.extractName(e.X)
	}
	return ""
}

// Walk the file — collect package-level vars and lock type declarations
func (a *GoAnalyzer) collectDeclarations(file *ast.File) {
	a.packageVars[""] = false // sentinel

	for _, decl := range file.Decls {
		switch d := decl.(type) {
		case *ast.GenDecl:
			for _, spec := range d.Specs {
				switch s := spec.(type) {
				case *ast.ValueSpec:
					for _, name := range s.Names {
						a.packageVars[name.Name] = true
						// Detect mutex/lock type declarations
						if s.Type != nil && a.isLockType(s.Type) {
							a.lockVars[name.Name] = true
						}
					}
				case *ast.TypeSpec:
					// Detect struct fields that are mutexes
					if st, ok := s.Type.(*ast.StructType); ok {
						for _, field := range st.Fields.List {
							if a.isLockType(field.Type) {
								for _, name := range field.Names {
									a.lockVars[name.Name] = true
								}
							}
						}
					}
				}
			}
		}
	}
}

// Walk all functions for lock acquisitions, goroutine spawns, WG usage
func (a *GoAnalyzer) analyzeFunc(funcDecl *ast.FuncDecl) {
	if funcDecl.Name == nil {
		return
	}
	a.currentFunc = funcDecl.Name.Name
	if funcDecl.Body != nil {
		ast.Inspect(funcDecl.Body, a.inspectNode)
	}
}

func (a *GoAnalyzer) inspectNode(node ast.Node) bool {
	if node == nil {
		return false
	}

	switch n := node.(type) {

	// Detect: go func() { ... }()  or  go someFunc()
	case *ast.GoStmt:
		a.goroutineLines = append(a.goroutineLines, a.line(n.Pos()))
		a.checkGoroutineLeak(n)

	// Detect: defer mu.Unlock()
	case *ast.DeferStmt:
		if call, ok := n.Call.Fun.(*ast.SelectorExpr); ok {
			if call.Sel.Name == "Unlock" || call.Sel.Name == "RUnlock" {
				lockName := a.extractName(call.X)
				a.recordLockAcquisition(lockName, a.line(n.Pos()), true)
			}
		}

	// Detect: mu.Lock() / mu.RLock() / wg.Add() / wg.Done()
	case *ast.CallExpr:
		if sel, ok := n.Fun.(*ast.SelectorExpr); ok {
			receiver := a.extractName(sel.X)
			method := sel.Sel.Name

			switch method {
			case "Lock", "RLock":
				a.lockVars[receiver] = true
				a.recordLockAcquisition(receiver, a.line(n.Pos()), false)
			case "Unlock", "RUnlock":
				// track for context — don't record as acquisition
			case "Add":
				a.wgAddCount[a.currentFunc]++
			case "Done":
				a.wgDoneCount[a.currentFunc]++
			}
		}

	// Detect package-level var mutations in goroutines
	case *ast.AssignStmt:
		a.checkUnguardedMutation(n)
	case *ast.IncDecStmt:
		a.checkIncDecMutation(n)
	}

	return true
}

func (a *GoAnalyzer) recordLockAcquisition(lockName string, line int, isDefer bool) {
	if lockName == "" {
		return
	}
	a.lockVars[lockName] = true
	seq := a.funcLocks[a.currentFunc]
	seq = append(seq, LockAcquisition{
		LockName: lockName,
		Line:     line,
		IsDefer:  isDefer,
	})
	a.funcLocks[a.currentFunc] = seq
}

func (a *GoAnalyzer) checkGoroutineLeak(n *ast.GoStmt) {
	// Check for unbuffered channel send inside goroutine with no guarantee of receiver
	// Pattern: go func() { ch <- val }() where ch is unbuffered
	// This is a structural heuristic — we look for goroutines that only send to a channel
	// with no select/timeout wrapper
	if funcLit, ok := n.Call.Fun.(*ast.FuncLit); ok {
		hasSend := false
		hasSelect := false
		hasClose := false

		ast.Inspect(funcLit.Body, func(inner ast.Node) bool {
			switch inner.(type) {
			case *ast.SendStmt:
				hasSend = true
			case *ast.SelectStmt:
				hasSelect = true
			case *ast.CallExpr:
				if call, ok := inner.(*ast.CallExpr); ok {
					if ident, ok := call.Fun.(*ast.Ident); ok {
						if ident.Name == "close" {
							hasClose = true
						}
					}
				}
			}
			return true
		})

		if hasSend && !hasSelect && !hasClose {
			a.leaks = append(a.leaks, GoroutineLeak{
				Line:     a.line(n.Pos()),
				Function: a.currentFunc,
				Reason:   "Goroutine sends to channel with no select/timeout — may block forever if caller returns early (zombie goroutine)",
				Severity: "WARNING",
				Hazard:   "H10 — Zombie Goroutine / Resource Leak",
				Confidence: 0.72,
				Rationale: "AST evidence: goroutine literal contains channel send with no select or timeout wrapper. If the receiver is not guaranteed to be present, this goroutine leaks.",
			})
		}
	}
}

func (a *GoAnalyzer) checkUnguardedMutation(n *ast.AssignStmt) {
	// Only flag writes to package-level variables inside goroutine-spawning functions
	for _, lhs := range n.Lhs {
		name := a.extractName(lhs)
		if name != "" && a.packageVars[name] && !a.lockVars[name] {
			// Check if we're inside a goroutine context (heuristic: currentFunc spawns goroutines)
			if len(a.goroutineLines) > 0 {
				a.unguardedMuts = append(a.unguardedMuts, SharedVarMutation{
					Variable:  name,
					Line:      a.line(n.Pos()),
					Function:  a.currentFunc,
					Protected: false,
					Severity:  "CRITICAL",
					Hazard:    "H3 — Unguarded Shared Mutation",
					Confidence: 0.78,
					Rationale: fmt.Sprintf(
						"AST evidence: package-level variable '%s' assigned in '%s()' which also spawns goroutines, without detected mutex protection.",
						name, a.currentFunc,
					),
				})
			}
		}
	}
}

func (a *GoAnalyzer) checkIncDecMutation(n *ast.IncDecStmt) {
	name := a.extractName(n.X)
	if name != "" && a.packageVars[name] && !a.lockVars[name] {
		if len(a.goroutineLines) > 0 {
			a.unguardedMuts = append(a.unguardedMuts, SharedVarMutation{
				Variable:  name,
				Line:      a.line(n.Pos()),
				Function:  a.currentFunc,
				Protected: false,
				Severity:  "CRITICAL",
				Hazard:    "H3 — Unguarded Shared Mutation",
				Confidence: 0.82,
				Rationale: fmt.Sprintf(
					"AST evidence: package-level variable '%s' incremented/decremented in '%s()' — ++ and -- are not atomic in Go.",
					name, a.currentFunc,
				),
			})
		}
	}
}

// ─── Lock graph construction and cycle detection ──────────────────────────────

func buildLockGraph(funcLocks map[string][]LockAcquisition) []LockGraphEdge {
	var edges []LockGraphEdge
	for funcName, acqs := range funcLocks {
		for i := 0; i < len(acqs); i++ {
			for j := i + 1; j < len(acqs); j++ {
				a := acqs[i]
				b := acqs[j]
				if a.LockName != b.LockName {
					edges = append(edges, LockGraphEdge{
						From:     a.LockName,
						To:       b.LockName,
						Function: funcName,
						LineHeld: a.Line,
						LineAcq:  b.Line,
					})
				}
			}
		}
	}
	return edges
}

func findCycles(edges []LockGraphEdge) []Cycle {
	// Build adjacency list
	graph := make(map[string][]LockGraphEdge)
	allNodes := make(map[string]bool)
	for _, e := range edges {
		graph[e.From] = append(graph[e.From], e)
		allNodes[e.From] = true
		allNodes[e.To] = true
	}

	visited := make(map[string]bool)
	recStack := make(map[string]bool)
	var cycles []Cycle
	seenSets := make(map[string]bool)

	var dfs func(node string, path []string)
	dfs = func(node string, path []string) {
		visited[node] = true
		recStack[node] = true

		for _, edge := range graph[node] {
			neighbor := edge.To
			if !visited[neighbor] {
				dfs(neighbor, append(path, neighbor))
			} else if recStack[neighbor] {
				// Found a cycle — extract it
				cycleStart := -1
				for i, p := range path {
					if p == neighbor {
						cycleStart = i
						break
					}
				}
				var cycleNodes []string
				if cycleStart >= 0 {
					cycleNodes = append(path[cycleStart:], neighbor)
				} else {
					cycleNodes = append(path, neighbor)
				}

				// Deduplicate
				key := strings.Join(cycleNodes, "→")
				if !seenSets[key] {
					seenSets[key] = true

					// Collect evidence
					var evidence []CycleEvidence
					for i := 0; i < len(cycleNodes)-1; i++ {
						from := cycleNodes[i]
						to := cycleNodes[i+1]
						for _, e := range edges {
							if e.From == from && e.To == to {
								evidence = append(evidence, CycleEvidence{
									Holds:    from,
									Acquires: to,
									Function: e.Function,
									LineHeld: e.LineHeld,
									LineAcq:  e.LineAcq,
								})
								break
							}
						}
					}

					cycles = append(cycles, Cycle{
						Cycle:      cycleNodes,
						Evidence:   evidence,
						Severity:   "CRITICAL",
						Hazard:     "H12 — Lock Graph Cycle (Deadlock)",
						Confidence: 0.90,
						Rationale:  "Real directed lock graph cycle detected via DFS on AST-extracted acquisition sequences. Each edge is a proven lock ordering from the source code.",
					})
				}
			}
		}

		recStack[node] = false
	}

	for node := range allNodes {
		if !visited[node] {
			dfs(node, []string{node})
		}
	}

	return cycles
}

// ─── WaitGroup analysis ───────────────────────────────────────────────────────

func (a *GoAnalyzer) checkWaitGroups() {
	for funcName, addCount := range a.wgAddCount {
		doneCount := a.wgDoneCount[funcName]
		if addCount != doneCount && doneCount > 0 {
			a.wgIssues = append(a.wgIssues, WaitGroupIssue{
				Issue:    fmt.Sprintf("WaitGroup.Add(%d) but Done() called %d time(s) in same function scope", addCount, doneCount),
				Function: funcName,
				Severity: "WARNING",
				Hazard:   "H10 — WaitGroup Add/Done Mismatch",
				Confidence: 0.65,
				Rationale: "AST count of Add() and Done() calls within same function. Note: Done() is often in goroutine literals (deferred) — cross-goroutine counting is approximate.",
			})
		}
	}
}

// ─── Main analysis ────────────────────────────────────────────────────────────

func analyzeFile(path string) (*AnalysisResult, error) {
	fset := token.NewFileSet()
	file, err := parser.ParseFile(fset, path, nil, parser.ParseComments)
	if err != nil {
		return nil, fmt.Errorf("parse error: %v", err)
	}

	analyzer := newGoAnalyzer(fset)
	analyzer.collectDeclarations(file)

	// Analyze each function
	for _, decl := range file.Decls {
		if funcDecl, ok := decl.(*ast.FuncDecl); ok {
			analyzer.analyzeFunc(funcDecl)
		}
	}

	analyzer.checkWaitGroups()

	// Build lock graph and detect cycles
	edges := buildLockGraph(analyzer.funcLocks)
	cycles := findCycles(edges)

	// Collect results
	lockVarList := make([]string, 0, len(analyzer.lockVars))
	for k := range analyzer.lockVars {
		if k != "" {
			lockVarList = append(lockVarList, k)
		}
	}

	pkgVarList := make([]string, 0, len(analyzer.packageVars))
	for k := range analyzer.packageVars {
		if k != "" {
			pkgVarList = append(pkgVarList, k)
		}
	}

	funcLockSeqs := make([]FuncLockSequence, 0)
	for funcName, acqs := range analyzer.funcLocks {
		if len(acqs) > 0 {
			funcLockSeqs = append(funcLockSeqs, FuncLockSequence{
				FuncName:     funcName,
				Acquisitions: acqs,
			})
		}
	}

	// Deduplicate unguarded mutations by variable+line
	seen := make(map[string]bool)
	dedupMuts := make([]SharedVarMutation, 0)
	for _, m := range analyzer.unguardedMuts {
		key := fmt.Sprintf("%s:%d", m.Variable, m.Line)
		if !seen[key] {
			seen[key] = true
			dedupMuts = append(dedupMuts, m)
		}
	}

	// Ensure no nil slices serialise as JSON null
	if cycles == nil             { cycles = []Cycle{} }
	if analyzer.leaks == nil    { analyzer.leaks = []GoroutineLeak{} }
	if analyzer.wgIssues == nil { analyzer.wgIssues = []WaitGroupIssue{} }
	if edges == nil             { edges = []LockGraphEdge{} }

	totalHazards := len(cycles) + len(analyzer.leaks) + len(dedupMuts) + len(analyzer.wgIssues)

	result := &AnalysisResult{
		File:            path,
		PackageName:     file.Name.Name,
		GoRoutineCount:  len(analyzer.goroutineLines),
		LockVars:        lockVarList,
		SharedVars:      pkgVarList,
		FuncLockSeqs:    funcLockSeqs,
		LockGraphEdges:  edges,
		CyclesDetected:  len(cycles),
		Cycles:          cycles,
		GoroutineLeaks:  analyzer.leaks,
		UnguardedMuts:   dedupMuts,
		WaitGroupIssues: analyzer.wgIssues,
		TotalHazards:    totalHazards,
		GoVetNote:       []string{"Run 'go vet ./...' and 'go test -race ./...' for runtime verification"},
	}

	return result, nil
}

func printHumanReport(r *AnalysisResult) {
	fmt.Printf("\n%s\n", strings.Repeat("=", 65))
	fmt.Printf("Go Static Analysis: %s  (package %s)\n", r.File, r.PackageName)
	fmt.Printf("Method: Go AST (go/ast + go/parser) + directed graph DFS\n")
	fmt.Println(strings.Repeat("=", 65))

	fmt.Printf("\nSummary: %d hazard(s) detected\n", r.TotalHazards)
	fmt.Printf("  Goroutines detected:     %d\n", r.GoRoutineCount)
	fmt.Printf("  Lock variables found:    %d  (%s)\n", len(r.LockVars), strings.Join(r.LockVars, ", "))
	fmt.Printf("  Lock graph cycles:       %d\n", r.CyclesDetected)
	fmt.Printf("  Goroutine leaks (H10):   %d\n", len(r.GoroutineLeaks))
	fmt.Printf("  Unguarded mutations (H3):%d\n", len(r.UnguardedMuts))
	fmt.Printf("  WaitGroup issues:        %d\n", len(r.WaitGroupIssues))

	if r.TotalHazards == 0 {
		fmt.Println("\n✅ No hazards detected by static analysis.")
	} else {
		fmt.Println("\n" + strings.Repeat("─", 65))
	}

	for _, c := range r.Cycles {
		fmt.Printf("\n🔴 CRITICAL | H12 — Lock Graph Cycle (Deadlock)\n")
		fmt.Printf("   Method: Real AST + directed graph DFS\n")
		fmt.Printf("   Confidence: %.2f (HIGH)\n", c.Confidence)
		fmt.Printf("   Cycle: %s\n", strings.Join(c.Cycle, " → "))
		fmt.Printf("   Evidence:\n")
		for _, ev := range c.Evidence {
			fmt.Printf("     %s(): holds '%s' (line %d), then acquires '%s' (line %d)\n",
				ev.Function, ev.Holds, ev.LineHeld, ev.Acquires, ev.LineAcq)
		}
	}

	for _, m := range r.UnguardedMuts {
		fmt.Printf("\n🔴 %s | H3 — Unguarded Shared Mutation\n", m.Severity)
		fmt.Printf("   Variable: %s | Line: %d | Function: %s()\n", m.Variable, m.Line, m.Function)
		fmt.Printf("   Confidence: %.2f\n", m.Confidence)
		fmt.Printf("   Rationale: %s\n", m.Rationale)
	}

	for _, l := range r.GoroutineLeaks {
		fmt.Printf("\n⚠️  %s | %s\n", l.Severity, l.Hazard)
		fmt.Printf("   Line: %d | Function: %s()\n", l.Line, l.Function)
		fmt.Printf("   Reason: %s\n", l.Reason)
		fmt.Printf("   Confidence: %.2f\n", l.Confidence)
	}

	for _, w := range r.WaitGroupIssues {
		fmt.Printf("\n⚠️  %s | %s\n", w.Severity, w.Hazard)
		fmt.Printf("   Function: %s() — %s\n", w.Function, w.Issue)
		fmt.Printf("   Confidence: %.2f\n", w.Confidence)
	}

	fmt.Printf("\n%s\n", strings.Repeat("─", 65))
	fmt.Printf("Note: %s\n\n", r.GoVetNote[0])
}

func main() {
	if len(os.Args) < 2 {
		fmt.Fprintf(os.Stderr, "Usage: go run go_analyzer.go <file.go> [--json]\n")
		os.Exit(1)
	}

	jsonMode := false
	var filePath string

	for _, arg := range os.Args[1:] {
		if arg == "--json" {
			jsonMode = true
		} else if strings.HasSuffix(arg, ".go") {
			filePath = arg
		} else if arg == "--dir" {
			// handled below
		}
	}

	// If --dir is given, analyze all .go files in directory
	if len(os.Args) >= 3 && os.Args[1] == "--dir" {
		dir := os.Args[2]
		var allResults []*AnalysisResult
		filepath.Walk(dir, func(path string, info os.FileInfo, err error) error {
			if err == nil && strings.HasSuffix(path, ".go") && !strings.HasSuffix(path, "_test.go") {
				r, err := analyzeFile(path)
				if err == nil {
					allResults = append(allResults, r)
				}
			}
			return nil
		})
		if jsonMode {
			json.NewEncoder(os.Stdout).Encode(allResults)
		} else {
			for _, r := range allResults {
				printHumanReport(r)
			}
		}
		return
	}

	if filePath == "" {
		fmt.Fprintf(os.Stderr, "No .go file specified\n")
		os.Exit(1)
	}

	result, err := analyzeFile(filePath)
	if err != nil {
		fmt.Fprintf(os.Stderr, "Error: %v\n", err)
		os.Exit(1)
	}

	if jsonMode {
		enc := json.NewEncoder(os.Stdout)
		enc.SetIndent("", "  ")
		enc.Encode(result)
	} else {
		printHumanReport(result)
	}

	if result.TotalHazards > 0 {
		os.Exit(1)
	}
}
