package main

import (
	"encoding/json"
	"flag"
	"fmt"
	"go/ast"
	"go/parser"
	"go/token"
	"os"
	"path/filepath"
	"strconv"
	"strings"
)

type field struct {
	Path       string `json:"path"`
	Type       string `json:"type"`
	Default    any    `json:"default"`
	HasDefault bool   `json:"hasDefault"`
	Secret     bool   `json:"secret"`
	Required   bool   `json:"required"`
	Tunable    bool   `json:"tunable"`
}

type contract struct {
	SchemaVersion int     `json:"schemaVersion"`
	Fields        []field `json:"fields"`
}

func fail(format string, args ...any) {
	fmt.Fprintf(os.Stderr, "::error::"+format+"\n", args...)
	os.Exit(1)
}

func validateMetadata(c contract) map[string]field {
	if c.SchemaVersion != 1 {
		fail("config contract schemaVersion must be 1")
	}
	fields := make(map[string]field, len(c.Fields))
	for _, f := range c.Fields {
		if f.Path == "" {
			fail("config contract contains empty path")
		}
		if _, exists := fields[f.Path]; exists {
			fail("duplicate config field: %s", f.Path)
		}
		fields[f.Path] = f
		switch f.Type {
		case "string", "integer", "number", "boolean", "list":
		default:
			fail("%s: invalid type %q", f.Path, f.Type)
		}
		if f.Secret && f.Tunable {
			fail("%s: secret field must not be tunable in Config repository", f.Path)
		}
		if !f.HasDefault && !f.Required {
			fail("%s: must declare a default or be required", f.Path)
		}
		if f.Tunable && !f.HasDefault && !f.Required {
			fail("%s: tunable field must have a default or be required", f.Path)
		}
		if f.HasDefault {
			switch f.Type {
			case "string":
				if _, ok := f.Default.(string); !ok {
					fail("%s: string default has wrong type %T", f.Path, f.Default)
				}
			case "boolean":
				if _, ok := f.Default.(bool); !ok {
					fail("%s: boolean default has wrong type %T", f.Path, f.Default)
				}
			case "integer":
				v, ok := f.Default.(float64)
				if !ok || v != float64(int(v)) {
					fail("%s: integer default has wrong type %T", f.Path, f.Default)
				}
			case "number":
				if _, ok := f.Default.(float64); !ok {
					fail("%s: number default has wrong type %T", f.Path, f.Default)
				}
			case "list":
				if _, ok := f.Default.([]any); !ok {
					fail("%s: list default has wrong type %T", f.Path, f.Default)
				}
			}
		}
	}
	return fields
}

func readableKey(key string, fields map[string]field) bool {
	if _, ok := fields[key]; ok {
		return true
	}
	prefix := key + "."
	for path := range fields {
		if strings.HasPrefix(path, prefix) {
			return true
		}
	}
	return false
}

type parsedFile struct {
	path string
	rel  string
	file *ast.File
}

func collectConsts(files []parsedFile) map[string]map[string]string {
	constsByDir := map[string]map[string]string{}
	for _, pf := range files {
		dir := filepath.Dir(pf.path)
		consts := constsByDir[dir]
		if consts == nil {
			consts = map[string]string{}
			constsByDir[dir] = consts
		}
		ast.Inspect(pf.file, func(node ast.Node) bool {
			gen, ok := node.(*ast.GenDecl)
			if !ok || gen.Tok != token.CONST {
				return true
			}
			for _, spec := range gen.Specs {
				valueSpec, ok := spec.(*ast.ValueSpec)
				if !ok {
					continue
				}
				for index, name := range valueSpec.Names {
					if index >= len(valueSpec.Values) {
						continue
					}
					literal, ok := valueSpec.Values[index].(*ast.BasicLit)
					if !ok || literal.Kind != token.STRING {
						continue
					}
					if value, err := strconv.Unquote(literal.Value); err == nil {
						consts[name.Name] = value
					}
				}
			}
			return true
		})
	}
	return constsByDir
}

func main() {
	contractPath := flag.String("contract", "", "config schema JSON")
	sourceRoot := flag.String("source-root", ".", "Go source root to scan")
	flag.Parse()
	raw, err := os.ReadFile(*contractPath)
	if err != nil {
		fail("read config contract: %v", err)
	}
	var parsed contract
	if err := json.Unmarshal(raw, &parsed); err != nil {
		fail("parse config contract: %v", err)
	}
	fields := validateMetadata(parsed)

	fset := token.NewFileSet()
	var files []parsedFile
	err = filepath.WalkDir(*sourceRoot, func(path string, entry os.DirEntry, walkErr error) error {
		if walkErr != nil {
			return walkErr
		}
		if entry.IsDir() {
			rel, _ := filepath.Rel(*sourceRoot, path)
			switch entry.Name() {
			case "hack", "testutil", ".git", "vendor":
				return filepath.SkipDir
			}
			if rel == "cmd" {
				return filepath.SkipDir
			}
			return nil
		}
		if !strings.HasSuffix(entry.Name(), ".go") || strings.HasSuffix(entry.Name(), "_test.go") {
			return nil
		}
		file, parseErr := parser.ParseFile(fset, path, nil, 0)
		if parseErr != nil {
			return parseErr
		}
		rel, _ := filepath.Rel(*sourceRoot, path)
		files = append(files, parsedFile{path: path, rel: rel, file: file})
		return nil
	})
	if err != nil {
		fail("scan config reads: %v", err)
	}
	constsByDir := collectConsts(files)
	reads := map[string]string{}
	for _, pf := range files {
		consts := constsByDir[filepath.Dir(pf.path)]
		ast.Inspect(pf.file, func(node ast.Node) bool {
			call, ok := node.(*ast.CallExpr)
			if !ok {
				return true
			}
			selector, ok := call.Fun.(*ast.SelectorExpr)
			if !ok {
				return true
			}
			name := selector.Sel.Name
			isConfigGet := name == "MustGet" || name == "MustGetWithEnv"
			if name == "Get" {
				if ident, ok := selector.X.(*ast.Ident); ok && ident.Name == "cfg" {
					isConfigGet = true
				}
			}
			if !isConfigGet || len(call.Args) < 2 {
				return true
			}
			key := ""
			switch value := call.Args[1].(type) {
			case *ast.BasicLit:
				if value.Kind != token.STRING {
					return true
				}
				unquoted, unquoteErr := strconv.Unquote(value.Value)
				if unquoteErr != nil {
					return true
				}
				key = unquoted
			case *ast.Ident:
				key = consts[value.Name]
			default:
				return true
			}
			if key != "" {
				reads[key] = pf.rel
			}
			return true
		})
	}
	failed := false
	for key, file := range reads {
		if !readableKey(key, fields) {
			fmt.Fprintf(os.Stderr, "::error::%s reads undeclared config key %q\n", file, key)
			failed = true
		}
	}
	if failed {
		os.Exit(1)
	}
	fmt.Printf("validated config contract: %d fields, %d read keys\n", len(fields), len(reads))
}
