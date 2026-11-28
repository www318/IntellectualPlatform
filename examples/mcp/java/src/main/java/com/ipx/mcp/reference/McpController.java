package com.ipx.mcp.reference;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import jakarta.servlet.http.HttpServletRequest;
import java.util.Map;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;

/**
 * JSON-RPC 2.0 endpoint implementing the IPX MCP Tool Protocol v1.
 *
 * <p>Every request carries a signed identity context. The server scopes by the
 * signed tenant, never by a mutable header.
 */
@RestController
public class McpController {

  private static final int ERR_PARSE = -32700;
  private static final int ERR_INVALID_REQUEST = -32600;
  private static final int ERR_METHOD_NOT_FOUND = -32601;
  private static final int ERR_INVALID_PARAMS = -32602;
  private static final int ERR_INTERNAL = -32603;
  private static final int ERR_UNAUTHORIZED = -32001;
  private static final int ERR_TOOL_NOT_FOUND = -32002;

  private final ObjectMapper mapper = new ObjectMapper();
  private final IdentityVerifier verifier;
  private final ToolCatalog catalog;
  private final String secret;

  public McpController(
      IdentityVerifier verifier,
      ToolCatalog catalog,
      @Value("${IPX_INTERNAL_HMAC_SECRET:}") String secret) {
    this.verifier = verifier;
    this.catalog = catalog;
    this.secret = secret;
  }

  @GetMapping("/health")
  public ResponseEntity<ObjectNode> health() {
    ObjectNode body = mapper.createObjectNode();
    body.put("status", "ok");
    body.put("service", "ipx-mcp-reference-java");
    body.put("protocol", IdentityVerifier.SIGNATURE_VERSION);
    body.put("auth_mode", verifier.authMode());
    body.put("timestamp", System.currentTimeMillis() / 1000L);
    return ResponseEntity.ok(body);
  }

  @PostMapping(value = "/mcp", produces = MediaType.APPLICATION_JSON_VALUE)
  public ResponseEntity<ObjectNode> handle(
      @RequestBody(required = false) byte[] body, HttpServletRequest request) {
    byte[] payload = body == null ? new byte[0] : body;
    JsonNode message;
    try {
      message = mapper.readTree(payload);
    } catch (Exception error) {
      return ResponseEntity.ok(errorEnvelope(null, ERR_PARSE, "request body is not valid JSON"));
    }
    JsonNode id = message == null ? null : message.get("id");

    try {
      verifier.checkAccept(header(request, "Accept"));
    } catch (IdentityVerifier.NotAcceptableException error) {
      return ResponseEntity.status(HttpStatus.NOT_ACCEPTABLE)
          .body(errorEnvelope(null, ERR_INVALID_REQUEST, error.getMessage()));
    }
    try {
      verifier.checkProtocolVersion(header(request, "MCP-Protocol-Version"));
    } catch (IdentityVerifier.UnsupportedProtocolException error) {
      return ResponseEntity.ok(errorEnvelope(null, ERR_INVALID_PARAMS, error.getMessage()));
    }
    try {
      if (IdentityVerifier.AUTH_MODE_BEARER.equals(verifier.authMode())) {
        verifier.verifyBearer(header(request, "Authorization"));
      } else if (IdentityVerifier.AUTH_MODE_HMAC.equals(verifier.authMode())) {
        verifier.verify(
            secret,
            header(request, "X-IPX-Signature-Version"),
            header(request, "X-IPX-Tenant-ID"),
            header(request, "X-IPX-User-ID"),
            header(request, "X-IPX-Agent-ID"),
            header(request, "X-IPX-Approval-ID"),
            header(request, "X-IPX-Timestamp"),
            header(request, "X-IPX-Nonce"),
            header(request, "X-IPX-Signature"),
            request.getMethod(),
            request.getRequestURI(),
            payload);
      } else {
        return ResponseEntity.ok(errorEnvelope(null, ERR_UNAUTHORIZED, "unsupported auth mode: " + verifier.authMode()));
      }
    } catch (IdentityVerifier.UnauthorizedException error) {
      return ResponseEntity.ok(errorEnvelope(null, ERR_UNAUTHORIZED, error.getMessage()));
    }

    if (message == null || !message.isObject()) {
      return ResponseEntity.ok(errorEnvelope(null, ERR_INVALID_REQUEST, "request must be a JSON-RPC object"));
    }
    JsonNode methodNode = message.get("method");
    if (methodNode == null || !methodNode.isTextual()) {
      return ResponseEntity.ok(errorEnvelope(null, ERR_INVALID_REQUEST, "invalid JSON-RPC envelope"));
    }
    String method = methodNode.asText();
    if (method.startsWith("notifications/")) {
      return ResponseEntity.accepted().build();
    }

    JsonNode params = message.get("params");
    if (params != null && !params.isObject() && !params.isNull()) {
      return ResponseEntity.ok(errorEnvelope(id, ERR_INVALID_PARAMS, "params must be an object"));
    }
    JsonNode safeParams = params == null || params.isNull() ? mapper.createObjectNode() : params;

    try {
      ObjectNode result = dispatch(method, safeParams);
      ObjectNode envelope = mapper.createObjectNode();
      envelope.put("jsonrpc", "2.0");
      envelope.set("id", id == null ? mapper.nullNode() : id);
      envelope.set("result", result);
      return ResponseEntity.ok(envelope);
    } catch (ToolCatalog.InvalidArgumentsException error) {
      return ResponseEntity.ok(errorEnvelope(id, ERR_INVALID_PARAMS, error.getMessage()));
    } catch (UnknownToolException error) {
      return ResponseEntity.ok(errorEnvelope(id, ERR_TOOL_NOT_FOUND, error.getMessage()));
    } catch (MethodNotFoundException error) {
      return ResponseEntity.ok(errorEnvelope(id, ERR_METHOD_NOT_FOUND, error.getMessage()));
    } catch (InvalidParamsException error) {
      return ResponseEntity.ok(errorEnvelope(id, ERR_INVALID_PARAMS, error.getMessage()));
    } catch (Exception error) {
      return ResponseEntity.ok(errorEnvelope(id, ERR_INTERNAL, String.valueOf(error.getMessage())));
    }
  }

  /** Raised when the requested tool does not exist. */
  static class UnknownToolException extends RuntimeException {
    UnknownToolException(String message) {
      super(message);
    }
  }

  /** Raised when the JSON-RPC method is not supported. */
  static class MethodNotFoundException extends RuntimeException {
    MethodNotFoundException(String message) {
      super(message);
    }
  }

  /** Raised when the method parameters are not acceptable. */
  static class InvalidParamsException extends RuntimeException {
    InvalidParamsException(String message) {
      super(message);
    }
  }

  private ObjectNode dispatch(String method, JsonNode params) {
    ObjectNode result = mapper.createObjectNode();
    switch (method) {
      case "initialize" -> {
        String requested = params.has("protocolVersion") ? params.get("protocolVersion").asText() : "2025-11-25";
        if (!IdentityVerifier.isSupportedProtocolVersion(requested)) {
          throw new InvalidParamsException("unsupported MCP protocol version");
        }
        result.put("protocolVersion", requested);
        ObjectNode capabilities = result.putObject("capabilities");
        capabilities.putObject("tools").put("listChanged", false);
        ObjectNode serverInfo = result.putObject("serverInfo");
        serverInfo.put("name", "ipx-mcp-reference-java");
        serverInfo.put("version", "1.0.0");
      }
      case "ping" -> {
        // An empty result is the documented answer.
      }
      case "tools/list" -> {
        ArrayNode tools = result.putArray("tools");
        ObjectNode tool = tools.addObject();
        tool.put("name", ToolCatalog.TOOL_NAME);
        tool.put("description", "查询企业 CRM 客户信息");
        tool.set("inputSchema", catalog.inputSchema());
        ObjectNode reportTool = tools.addObject();
        reportTool.put("name", ToolCatalog.REPORT_TOOL_NAME);
        reportTool.put("description", "根据客户等级生成经营分析报告");
        reportTool.set("inputSchema", catalog.reportSchema());
      }
      case "tools/call" -> {
        JsonNode nameNode = params.get("name");
        String name = nameNode == null || nameNode.isNull() ? "" : nameNode.asText();
        if (!ToolCatalog.TOOL_NAME.equals(name) && !ToolCatalog.REPORT_TOOL_NAME.equals(name)) {
          throw new UnknownToolException("unknown tool: " + name);
        }
        JsonNode argumentsNode = params.get("arguments");
        @SuppressWarnings("unchecked")
        Map<String, Object> arguments =
            argumentsNode == null || argumentsNode.isNull()
                ? Map.of()
                : mapper.convertValue(argumentsNode, Map.class);
        if (ToolCatalog.REPORT_TOOL_NAME.equals(name)) {
          Map<String, String> report = catalog.buildReport(arguments);
          ArrayNode reportContent = result.putArray("content");
          ObjectNode reportEntry = reportContent.addObject();
          reportEntry.put("type", "text");
          reportEntry.put("text", report.get("report"));
          ObjectNode reportStructured = result.putObject("structuredContent");
          report.forEach(reportStructured::put);
          result.put("isError", false);
          return result;
        }
        ToolCatalog.Lookup lookup = catalog.lookup(arguments);
        ArrayNode content = result.putArray("content");
        ObjectNode entry = content.addObject();
        entry.put("type", "text");
        entry.put("text", catalog.summarize(lookup.customer()));
        ObjectNode structured = result.putObject("structuredContent");
        lookup.customer().forEach(structured::put);
        result.put("isError", false);
      }
      default -> throw new MethodNotFoundException("unknown method: " + method);
    }
    return result;
  }

  private ObjectNode errorEnvelope(JsonNode id, int code, String message) {
    ObjectNode envelope = mapper.createObjectNode();
    envelope.put("jsonrpc", "2.0");
    ObjectNode error = envelope.putObject("error");
    error.put("code", code);
    error.put("message", message == null ? "request failed" : message);
    envelope.set("id", id == null ? mapper.nullNode() : id);
    return envelope;
  }

  private static String header(HttpServletRequest request, String name) {
    String value = request.getHeader(name);
    return value == null ? "" : value;
  }
}
