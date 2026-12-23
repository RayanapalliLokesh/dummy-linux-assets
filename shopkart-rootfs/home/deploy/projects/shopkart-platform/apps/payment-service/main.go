// ShopKart payment-service (Go, stdlib only). logfmt-ish structured logs via slog.
package main

import (
	"encoding/json"
	"log/slog"
	"math/rand"
	"net/http"
	"os"
	"strconv"
	"time"
)

type chargeReq struct {
	OrderID     string `json:"orderId"`
	AmountCents int64  `json:"amountCents"`
}

func envFloat(k string, def float64) float64 {
	if v, err := strconv.ParseFloat(os.Getenv(k), 64); err == nil {
		return v
	}
	return def
}

func main() {
	log := slog.New(slog.NewTextHandler(os.Stdout, nil))
	declineRate := envFloat("CHAOS_DECLINE_RATE", 0.05)
	slowMs := envFloat("CHAOS_SLOW_MS", 0)

	mux := http.NewServeMux()
	mux.HandleFunc("GET /health", func(w http.ResponseWriter, _ *http.Request) { w.Write([]byte(`{"status":"UP"}`)) })
	mux.HandleFunc("POST /api/v1/charge", func(w http.ResponseWriter, r *http.Request) {
		start := time.Now()
		var req chargeReq
		if err := json.NewDecoder(r.Body).Decode(&req); err != nil || req.AmountCents <= 0 {
			http.Error(w, `{"error":"bad request"}`, http.StatusBadRequest)
			return
		}
		time.Sleep(time.Duration(slowMs) * time.Millisecond)
		status := http.StatusOK
		if rand.Float64() < declineRate {
			status = http.StatusPaymentRequired
		}
		w.WriteHeader(status)
		json.NewEncoder(w).Encode(map[string]any{"orderId": req.OrderID, "approved": status == 200})
		log.Info("charge processed", "order_id", req.OrderID, "amount_cents", req.AmountCents, "status", status, "duration_ms", time.Since(start).Milliseconds())
	})
	addr := ":" + getenv("PORT", "8080")
	log.Info("listening", "addr", addr)
	if err := http.ListenAndServe(addr, mux); err != nil {
		log.Error("server failed", "err", err)
		os.Exit(1)
	}
}

func getenv(k, d string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return d
}
