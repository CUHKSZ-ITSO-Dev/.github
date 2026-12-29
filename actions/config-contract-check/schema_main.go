// Command schema prints a business module's runtime config contract as JSON.
package main

import (
	"encoding/json"
	"fmt"
	"os"

	"__CONTRACT_PACKAGE__"
)

func main() {
	payload := struct {
		SchemaVersion int                    `json:"schemaVersion"`
		Fields        []configcontract.Field `json:"fields"`
	}{SchemaVersion: 1, Fields: configcontract.Fields}
	encoder := json.NewEncoder(os.Stdout)
	encoder.SetIndent("", "  ")
	if err := encoder.Encode(payload); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
