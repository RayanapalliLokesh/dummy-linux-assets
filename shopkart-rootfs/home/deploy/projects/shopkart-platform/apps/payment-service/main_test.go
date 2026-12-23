package main

import "testing"

func TestGetenvDefault(t *testing.T) {
	if got := getenv("SHOPKART_DOES_NOT_EXIST", "x"); got != "x" {
		t.Fatalf("want x, got %s", got)
	}
}
