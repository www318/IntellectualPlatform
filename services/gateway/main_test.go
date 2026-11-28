package main

import (
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

// upstream records what the gateway forwarded and answers 200.
func upstream(t *testing.T) (*httptest.Server, *http.Request) {
	t.Helper()
	var seen *http.Request
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		seen = r.Clone(r.Context())
		w.WriteHeader(http.StatusOK)
		_, _ = w.Write([]byte(`{"upstream":true}`))
	}))
	t.Cleanup(server.Close)
	return server, seen
}

func TestLiveHealthNeedsNoUpstream(t *testing.T) {
	mux := newMux("http://127.0.0.1:1", "http://127.0.0.1:2")
	recorder := httptest.NewRecorder()
	mux.ServeHTTP(recorder, httptest.NewRequest(http.MethodGet, "/health/live", nil))
	if recorder.Code != http.StatusNoContent {
		t.Fatalf("expected 204, got %d", recorder.Code)
	}
}

func TestAuthRoutesToIdentity(t *testing.T) {
	server, _ := upstream(t)
	mux := newMux(server.URL, "http://127.0.0.1:2")
	recorder := httptest.NewRecorder()
	request := httptest.NewRequest(http.MethodPost, "/api/v1/auth/login", strings.NewReader("{}"))
	request.Header.Set("X-Request-Id", "trace-1")

	mux.ServeHTTP(recorder, request)

	if recorder.Code != http.StatusOK {
		t.Fatalf("expected 200, got %d", recorder.Code)
	}
	if !strings.Contains(recorder.Body.String(), "upstream") {
		t.Fatalf("body was not proxied: %s", recorder.Body.String())
	}
}

func TestKnowledgeRoutesToThePythonAPI(t *testing.T) {
	var path, requestID string
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		path = r.URL.Path
		requestID = r.Header.Get("X-Request-Id")
		w.WriteHeader(http.StatusOK)
	}))
	defer server.Close()
	mux := newMux("http://127.0.0.1:2", server.URL)
	recorder := httptest.NewRecorder()
	request := httptest.NewRequest(http.MethodPost, "/api/knowledge-bases/kb-1/agent", strings.NewReader("{}"))
	request.Header.Set("X-Request-Id", "trace-2")

	mux.ServeHTTP(recorder, request)

	if recorder.Code != http.StatusOK {
		t.Fatalf("expected 200, got %d", recorder.Code)
	}
	if path != "/api/knowledge-bases/kb-1/agent" {
		t.Fatalf("path was rewritten to %q", path)
	}
	if requestID != "trace-2" {
		t.Fatalf("X-Request-Id was not propagated: %q", requestID)
	}
}

func TestUpstreamFailureIsBadGateway(t *testing.T) {
	// Nothing listens on port 1, so the proxy must fail closed.
	mux := newMux("http://127.0.0.1:1", "http://127.0.0.1:1")
	recorder := httptest.NewRecorder()
	mux.ServeHTTP(recorder, httptest.NewRequest(http.MethodGet, "/api/health", nil))
	if recorder.Code != http.StatusBadGateway {
		t.Fatalf("expected 502, got %d", recorder.Code)
	}
}

func TestPathTraversalIsRejected(t *testing.T) {
	server, _ := upstream(t)
	mux := newMux("http://127.0.0.1:2", server.URL)
	recorder := httptest.NewRecorder()

	mux.ServeHTTP(recorder, httptest.NewRequest(http.MethodGet, "/api/kb/..%2fadmin", nil))

	if recorder.Code != http.StatusBadRequest {
		t.Fatalf("expected 400, got %d", recorder.Code)
	}
}

func TestRequestBodyIsCapped(t *testing.T) {
	handler := requestLimit(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if _, err := io.Copy(io.Discard, r.Body); err != nil {
			http.Error(w, "too large", http.StatusRequestEntityTooLarge)
			return
		}
		w.WriteHeader(http.StatusOK)
	}))

	small := httptest.NewRequest(http.MethodPost, "/api/upload", strings.NewReader(strings.Repeat("a", 1024)))
	smallRecorder := httptest.NewRecorder()
	handler.ServeHTTP(smallRecorder, small)
	if smallRecorder.Code != http.StatusOK {
		t.Fatalf("small body was rejected: %d", smallRecorder.Code)
	}

	oversized := httptest.NewRequest(http.MethodPost, "/api/upload", strings.NewReader(strings.Repeat("a", (20<<20)+1024)))
	oversizedRecorder := httptest.NewRecorder()
	handler.ServeHTTP(oversizedRecorder, oversized)
	if oversizedRecorder.Code != http.StatusRequestEntityTooLarge {
		t.Fatalf("oversized body was accepted: %d", oversizedRecorder.Code)
	}
}
