package main

import (
	"log"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"strings"
	"time"
)

func main() {
	identity := env("IPX_IDENTITY_URL", "http://identity-java:8081")
	knowledge := env("IPX_KNOWLEDGE_URL", "http://knowledge-python:8000")
	server := &http.Server{
		Addr:              env("IPX_GATEWAY_ADDR", ":8080"),
		Handler:           requestLimit(newMux(identity, knowledge)),
		ReadHeaderTimeout: 5 * time.Second,
	}
	log.Printf("gateway listening on %s", server.Addr)
	log.Fatal(server.ListenAndServe())
}

// newMux builds the route table. Split out of main so the tests exercise the
// exact routing the process serves instead of a copy of it.
func newMux(identity, knowledge string) *http.ServeMux {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /health/live", func(w http.ResponseWriter, _ *http.Request) { w.WriteHeader(http.StatusNoContent) })
	mux.HandleFunc("/api/v1/auth/", proxy(identity, "/api/v1/auth/"))
	mux.HandleFunc("/api/v1/identity/", proxy(identity, "/api/v1/identity/"))
	mux.HandleFunc("/api/", proxy(knowledge, "/api/"))
	return mux
}

func proxy(target, prefix string) http.HandlerFunc {
	base, err := url.Parse(target)
	if err != nil {
		log.Fatalf("invalid upstream URL: %v", err)
	}
	return func(w http.ResponseWriter, r *http.Request) {
		if strings.Contains(r.URL.Path, "..") {
			http.Error(w, "invalid path", http.StatusBadRequest)
			return
		}
		proxy := httputil.NewSingleHostReverseProxy(base)
		proxy.Director = func(req *http.Request) {
			req.URL.Scheme = base.Scheme
			req.URL.Host = base.Host
			req.URL.Path = r.URL.Path
			req.Host = base.Host
			req.Header.Set("X-Request-Id", r.Header.Get("X-Request-Id"))
		}
		proxy.ErrorHandler = func(w http.ResponseWriter, _ *http.Request, err error) {
			log.Printf("upstream error: %v", err)
			http.Error(w, "upstream unavailable", http.StatusBadGateway)
		}
		proxy.ServeHTTP(w, r)
	}
}

func requestLimit(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		r.Body = http.MaxBytesReader(w, r.Body, 20<<20)
		next.ServeHTTP(w, r)
	})
}

func env(key, fallback string) string {
	if value := os.Getenv(key); value != "" {
		return value
	}
	return fallback
}
