// IPX MCP reference server — Go (standard library only).
//
// Implements the IPX MCP Tool Protocol v1:
//   - JSON-RPC 2.0 over Streamable HTTP (POST /mcp)
//   - HMAC identity context "ipx-mcp-context-v1"
//   - the shared crm_customer_lookup tool
//
// Run:
//
//	IPX_INTERNAL_HMAC_SECRET=dev-secret IPX_MCP_PORT=8203 ./server
package main

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"net/http"
	"os"
	"strconv"
	"strings"
	"time"
)

const (
	signatureVersion = "ipx-mcp-context-v1"
	maxBodyBytes     = 2 * 1024 * 1024
	clockSkewSeconds = 300
	authModeHmac     = "hmac"
	authModeBearer   = "bearer"

	errParse          = -32700
	errInvalidRequest = -32600
	errMethodNotFound = -32601
	errInvalidParams  = -32602
	errInternal       = -32603
	errUnauthorized   = -32001
	errToolNotFound   = -32002
)

var protocolVersions = map[string]bool{"2025-11-25": true, "2025-06-18": true, "2025-03-26": true}

const toolName = "crm_customer_lookup"

// The second tool of the reference chain: it consumes the output of the first
// one, which is what the orchestrator dependency handling is verified against.
const reportToolName = "crm_customer_report"

var reportToolSchema = map[string]any{
	"type": "object",
	"properties": map[string]any{
		"customer_id": map[string]any{"type": "string"},
		"level":       map[string]any{"type": "string"},
	},
	"required":             []string{"customer_id", "level"},
	"additionalProperties": false,
}

var toolSchema = map[string]any{
	"type": "object",
	"properties": map[string]any{
		"customer_id": map[string]any{"type": "string"},
	},
	"required":             []string{"customer_id"},
	"additionalProperties": false,
}

var customers = map[string]map[string]string{
	"C-10086": {"customer_id": "C-10086", "name": "张三", "level": "VIP"},
	"C-10087": {"customer_id": "C-10087", "name": "李四", "level": "NORMAL"},
}

type rpcError struct {
	Code    int    `json:"code"`
	Message string `json:"message"`
}

type rpcRequest struct {
	JSONRPC string          `json:"jsonrpc"`
	ID      json.RawMessage `json:"id"`
	Method  string          `json:"method"`
	Params  json.RawMessage `json:"params"`
}

func fail(code int, message string) error {
	return fmt.Errorf("%d: %s", code, message)
}

// failStatus carries an HTTP status next to the JSON-RPC error code.
func failStatus(code int, message string, status int) error {
	return fmt.Errorf("%d: %s", code, message)
}

// statusOf extracts the HTTP status a failure should be answered with.
func statusOf(err error) int {
	if err == nil {
		return http.StatusOK
	}
	if message, _, found := strings.Cut(err.Error(), ": "); found {
		if code, convErr := strconv.Atoi(message); convErr == nil && code == errInvalidRequest {
			return http.StatusNotAcceptable
		}
	}
	return http.StatusOK
}

func errorCode(err error) int {
	if err == nil {
		return errInternal
	}
	if code, _, found := strings.Cut(err.Error(), ": "); found {
		if parsed, convErr := strconv.Atoi(code); convErr == nil {
			return parsed
		}
	}
	return errInternal
}

func errorMessage(err error) string {
	if _, message, found := strings.Cut(err.Error(), ": "); found {
		return message
	}
	return err.Error()
}

func canonicalContext(tenantID, userID, agentID, approvalID, timestamp, nonce, method, path string, body []byte) string {
	sum := sha256.Sum256(body)
	parts := []string{
		signatureVersion, tenantID, userID, agentID, approvalID,
		timestamp, nonce, strings.ToUpper(method), path, hex.EncodeToString(sum[:]),
	}
	return strings.Join(parts, "\n")
}

func sign(secret, tenantID, userID, agentID, approvalID, timestamp, nonce, method, path string, body []byte) string {
	mac := hmac.New(sha256.New, []byte(secret))
	mac.Write([]byte(canonicalContext(tenantID, userID, agentID, approvalID, timestamp, nonce, method, path, body)))
	return hex.EncodeToString(mac.Sum(nil))
}

// authMode is the authentication mode of this server.
func authMode() string {
	mode := strings.ToLower(strings.TrimSpace(os.Getenv("IPX_MCP_AUTH_MODE")))
	if mode == "" {
		return authModeHmac
	}
	return mode
}

// verifyBearer validates a plain bearer token, used by enterprise facing
// tool servers.
func verifyBearer(r *http.Request) error {
	expected := os.Getenv("IPX_MCP_EXAMPLE_TOKEN")
	if expected == "" {
		return fail(errUnauthorized, "IPX_MCP_EXAMPLE_TOKEN is not configured")
	}
	header := r.Header.Get("Authorization")
	if len(header) < 7 || !strings.EqualFold(header[:7], "bearer ") {
		return fail(errUnauthorized, "missing bearer token")
	}
	supplied := strings.TrimSpace(header[7:])
	if !hmac.Equal([]byte(expected), []byte(supplied)) {
		return fail(errUnauthorized, "invalid bearer token")
	}
	return nil
}

// authenticate dispatches to the configured authentication mode. The HMAC mode
// is the platform internal contract and must not be weakened.
func authenticate(r *http.Request, body []byte) error {
	switch authMode() {
	case authModeBearer:
		return verifyBearer(r)
	case authModeHmac:
		return verifyIdentity(r, body)
	default:
		return fail(errUnauthorized, "unsupported auth mode: "+authMode())
	}
}

// checkAccept enforces the MCP transport requirement that the client accepts
// both content types.
func checkAccept(r *http.Request) error {
	accept := strings.ToLower(r.Header.Get("Accept"))
	if !strings.Contains(accept, "application/json") || !strings.Contains(accept, "text/event-stream") {
		return failStatus(errInvalidRequest, "Accept must include application/json and text/event-stream", http.StatusNotAcceptable)
	}
	return nil
}

// checkProtocolVersion refuses a protocol version the server does not implement.
func checkProtocolVersion(r *http.Request) error {
	version := strings.TrimSpace(r.Header.Get("MCP-Protocol-Version"))
	if version != "" && !protocolVersions[version] {
		return fail(errInvalidParams, "unsupported MCP protocol version: "+version)
	}
	return nil
}

// verifyIdentity validates the signed identity context. Every identity field
// must be covered by the signature.
func verifyIdentity(r *http.Request, body []byte) error {
	if r.Header.Get("X-IPX-Signature-Version") != signatureVersion {
		return fail(errUnauthorized, "unsupported signature version, expected "+signatureVersion)
	}
	tenantID := r.Header.Get("X-IPX-Tenant-ID")
	userID := r.Header.Get("X-IPX-User-ID")
	agentID := r.Header.Get("X-IPX-Agent-ID")
	approvalID := r.Header.Get("X-IPX-Approval-ID")
	timestamp := r.Header.Get("X-IPX-Timestamp")
	nonce := r.Header.Get("X-IPX-Nonce")
	signature := strings.ToLower(strings.TrimSpace(r.Header.Get("X-IPX-Signature")))
	for _, value := range []string{tenantID, userID, agentID, timestamp, nonce} {
		if strings.TrimSpace(value) == "" {
			return fail(errUnauthorized, "missing identity context")
		}
	}
	parsed, err := strconv.ParseInt(timestamp, 10, 64)
	if err != nil {
		return fail(errUnauthorized, "invalid timestamp")
	}
	if diff := time.Now().Unix() - parsed; diff > clockSkewSeconds || diff < -clockSkewSeconds {
		return fail(errUnauthorized, "request timestamp outside the allowed window")
	}
	expected := sign(os.Getenv("IPX_INTERNAL_HMAC_SECRET"), tenantID, userID, agentID, approvalID, timestamp, nonce, r.Method, r.URL.Path, body)
	if !hmac.Equal([]byte(expected), []byte(signature)) {
		return fail(errUnauthorized, "invalid internal signature")
	}
	return nil
}

func validateArguments(arguments map[string]any) (string, error) {
	for _, required := range toolSchema["required"].([]string) {
		if _, ok := arguments[required]; !ok {
			return "", fail(errInvalidParams, "missing required argument: "+required)
		}
	}
	properties := toolSchema["properties"].(map[string]any)
	for name := range arguments {
		if _, ok := properties[name]; !ok {
			return "", fail(errInvalidParams, "unexpected argument: "+name)
		}
	}
	value, ok := arguments["customer_id"].(string)
	if !ok {
		return "", fail(errInvalidParams, "argument customer_id must be a string")
	}
	if strings.TrimSpace(value) == "" {
		return "", fail(errInvalidParams, "customer_id must not be blank")
	}
	return strings.TrimSpace(value), nil
}

func buildReport(arguments map[string]any) (map[string]string, error) {
	if arguments == nil {
		return nil, fail(errInvalidParams, "arguments must be an object")
	}
	properties := reportToolSchema["properties"].(map[string]any)
	for _, required := range reportToolSchema["required"].([]string) {
		if _, ok := arguments[required]; !ok {
			return nil, fail(errInvalidParams, "missing required argument: "+required)
		}
	}
	for name := range arguments {
		if _, ok := properties[name]; !ok {
			return nil, fail(errInvalidParams, "unexpected argument: "+name)
		}
	}
	level, ok := arguments["level"].(string)
	if !ok {
		return nil, fail(errInvalidParams, "argument level must be a string")
	}
	level = strings.TrimSpace(level)
	if level != "VIP" && level != "NORMAL" && level != "UNKNOWN" {
		return nil, fail(errInvalidParams, "level must be VIP, NORMAL or UNKNOWN")
	}
	customerID, ok := arguments["customer_id"].(string)
	if !ok {
		return nil, fail(errInvalidParams, "argument customer_id must be a string")
	}
	customerID = strings.TrimSpace(customerID)
	return map[string]string{
		"customer_id": customerID,
		"level":       level,
		"report":      fmt.Sprintf("客户 %s 等级 %s，经营分析报告已生成", customerID, level),
	}, nil
}

func lookupCustomer(arguments map[string]any) (map[string]string, error) {
	customerID, err := validateArguments(arguments)
	if err != nil {
		return nil, err
	}
	if record, ok := customers[customerID]; ok {
		return record, nil
	}
	return map[string]string{"customer_id": customerID, "name": "未知客户", "level": "UNKNOWN"}, nil
}

func handleRPC(request rpcRequest) (any, error) {
	if request.JSONRPC != "2.0" || request.Method == "" {
		return nil, fail(errInvalidRequest, "invalid JSON-RPC envelope")
	}
	params := map[string]any{}
	if len(request.Params) > 0 {
		if err := json.Unmarshal(request.Params, &params); err != nil {
			return nil, fail(errInvalidParams, "params must be an object")
		}
	}
	switch request.Method {
	case "initialize":
		requested, _ := params["protocolVersion"].(string)
		if requested == "" {
			requested = "2025-11-25"
		}
		if !protocolVersions[requested] {
			return nil, fail(errInvalidParams, "unsupported MCP protocol version")
		}
		return map[string]any{
			"protocolVersion": requested,
			"capabilities":    map[string]any{"tools": map[string]any{"listChanged": false}},
			"serverInfo":      map[string]any{"name": "ipx-mcp-reference-go", "version": "1.0.0"},
		}, nil
	case "ping":
		return map[string]any{}, nil
	case "tools/list":
		return map[string]any{
			"tools": []any{
				map[string]any{
					"name":        toolName,
					"description": "查询企业 CRM 客户信息",
					"inputSchema": toolSchema,
				},
				map[string]any{
					"name":        reportToolName,
					"description": "根据客户等级生成经营分析报告",
					"inputSchema": reportToolSchema,
				},
			},
		}, nil
	case "tools/call":
		name, _ := params["name"].(string)
		if name != toolName && name != reportToolName {
			return nil, fail(errToolNotFound, "unknown tool: "+name)
		}
		arguments, _ := params["arguments"].(map[string]any)
		if arguments == nil {
			arguments = map[string]any{}
		}
		if name == reportToolName {
			report, err := buildReport(arguments)
			if err != nil {
				return nil, err
			}
			return map[string]any{
				"content":           []any{map[string]any{"type": "text", "text": report["report"]}},
				"structuredContent": report,
				"isError":           false,
			}, nil
		}
		record, err := lookupCustomer(arguments)
		if err != nil {
			return nil, err
		}
		summary := fmt.Sprintf("客户 %s 姓名 %s 等级 %s", record["customer_id"], record["name"], record["level"])
		return map[string]any{
			"content":           []any{map[string]any{"type": "text", "text": summary}},
			"structuredContent": record,
			"isError":           false,
		}, nil
	}
	return nil, fail(errMethodNotFound, "unknown method: "+request.Method)
}

func writeJSON(w http.ResponseWriter, status int, payload any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(payload)
}

func writeRPCError(w http.ResponseWriter, id json.RawMessage, code int, message string) {
	writeRPCErrorStatus(w, id, code, message, http.StatusOK)
}

func writeRPCErrorStatus(w http.ResponseWriter, id json.RawMessage, code int, message string, status int) {
	payload := map[string]any{"jsonrpc": "2.0", "error": rpcError{Code: code, Message: message}}
	if id != nil {
		payload["id"] = id
	}
	writeJSON(w, status, payload)
}

func main() {
	port := os.Getenv("IPX_MCP_PORT")
	if port == "" {
		port = "8203"
	}
	mux := http.NewServeMux()
	mux.HandleFunc("/health", func(w http.ResponseWriter, _ *http.Request) {
		writeJSON(w, http.StatusOK, map[string]any{
			"status": "ok", "service": "ipx-mcp-reference-go",
			"protocol": signatureVersion, "auth_mode": authMode(), "timestamp": time.Now().Unix(),
		})
	})
	mux.HandleFunc("/mcp", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			writeJSON(w, http.StatusNotFound, map[string]any{"error": "not found"})
			return
		}
		body, err := io.ReadAll(http.MaxBytesReader(w, r.Body, maxBodyBytes))
		if err != nil {
			writeJSON(w, http.StatusRequestEntityTooLarge, map[string]any{"error": "request too large"})
			return
		}
		secret := os.Getenv("IPX_INTERNAL_HMAC_SECRET")
		if authMode() == authModeHmac && secret == "" {
			writeRPCError(w, nil, errInternal, "IPX_INTERNAL_HMAC_SECRET is not configured")
			return
		}
		if err := checkAccept(r); err != nil {
			writeRPCErrorStatus(w, nil, errorCode(err), errorMessage(err), statusOf(err))
			return
		}
		if err := checkProtocolVersion(r); err != nil {
			writeRPCError(w, nil, errorCode(err), errorMessage(err))
			return
		}
		if err := authenticate(r, body); err != nil {
			writeRPCError(w, nil, errorCode(err), errorMessage(err))
			return
		}
		var request rpcRequest
		if err := json.Unmarshal(body, &request); err != nil {
			writeRPCError(w, nil, errParse, "request body is not valid JSON")
			return
		}
		if strings.HasPrefix(request.Method, "notifications/") {
			w.WriteHeader(http.StatusAccepted)
			return
		}
		result, err := handleRPC(request)
		if err != nil {
			writeRPCError(w, request.ID, errorCode(err), errorMessage(err))
			return
		}
		writeJSON(w, http.StatusOK, map[string]any{"jsonrpc": "2.0", "id": request.ID, "result": result})
	})
	log.Printf("ipx-mcp-reference-go listening on 127.0.0.1:%s", port)
	if err := http.ListenAndServe("127.0.0.1:"+port, mux); err != nil {
		log.Fatal(err)
	}
}
