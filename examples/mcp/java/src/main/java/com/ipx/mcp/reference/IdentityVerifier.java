package com.ipx.mcp.reference;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import org.springframework.stereotype.Component;

/**
 * Verifies the IPX MCP signed identity context.
 *
 * <p>The canonical string binds the tenant, user, agent and approval to the
 * request bytes. Any identity field that is changed after signing invalidates
 * the signature, so a holder of the shared secret cannot claim another tenant.
 */
@Component
public class IdentityVerifier {

  public static final String SIGNATURE_VERSION = "ipx-mcp-context-v1";
  private static final long CLOCK_SKEW_SECONDS = 300L;
  private static final String[] PROTOCOL_VERSIONS = {"2025-11-25", "2025-06-18", "2025-03-26"};
  public static final String AUTH_MODE_HMAC = "hmac";
  public static final String AUTH_MODE_BEARER = "bearer";

  /** Thrown when the identity context cannot be trusted. */
  public static class UnauthorizedException extends RuntimeException {
    public UnauthorizedException(String message) {
      super(message);
    }
  }

  /** Thrown when the client does not accept the MCP content types. */
  public static class NotAcceptableException extends RuntimeException {
    public NotAcceptableException(String message) {
      super(message);
    }
  }

  /** Thrown when the requested MCP protocol version is not implemented. */
  public static class UnsupportedProtocolException extends RuntimeException {
    public UnsupportedProtocolException(String message) {
      super(message);
    }
  }

  /** The verified identity chain of one request. */
  public record Identity(String tenantId, String userId, String agentId, String approvalId) {}

  public static boolean isSupportedProtocolVersion(String version) {
    for (String supported : PROTOCOL_VERSIONS) {
      if (supported.equals(version)) {
        return true;
      }
    }
    return false;
  }

  /** The authentication mode of this server. */
  public String authMode() {
    String mode = System.getenv("IPX_MCP_AUTH_MODE");
    if (mode == null || mode.isBlank()) {
      return AUTH_MODE_HMAC;
    }
    return mode.trim().toLowerCase();
  }

  /**
   * Validates a plain bearer token, used by enterprise facing tool servers.
   *
   * @param authorization the raw Authorization header
   */
  public void verifyBearer(String authorization) {
    String expected = System.getenv("IPX_MCP_EXAMPLE_TOKEN");
    if (expected == null || expected.isBlank()) {
      throw new UnauthorizedException("IPX_MCP_EXAMPLE_TOKEN is not configured");
    }
    if (authorization == null || !authorization.regionMatches(true, 0, "bearer ", 0, 7)) {
      throw new UnauthorizedException("missing bearer token");
    }
    String supplied = authorization.substring(7).trim();
    if (!MessageDigest.isEqual(
        expected.getBytes(StandardCharsets.UTF_8), supplied.getBytes(StandardCharsets.UTF_8))) {
      throw new UnauthorizedException("invalid bearer token");
    }
  }

  /**
   * The MCP transport requires the client to accept both content types.
   *
   * @throws NotAcceptableException when the Accept header is incomplete
   */
  public void checkAccept(String accept) {
    String value = accept == null ? "" : accept.toLowerCase();
    if (!value.contains("application/json") || !value.contains("text/event-stream")) {
      throw new NotAcceptableException("Accept must include application/json and text/event-stream");
    }
  }

  /**
   * A protocol version the server does not implement must be refused.
   *
   * @param version the MCP-Protocol-Version header
   */
  public void checkProtocolVersion(String version) {
    if (version != null && !version.isBlank() && !isSupportedProtocolVersion(version.trim())) {
      throw new UnsupportedProtocolException("unsupported MCP protocol version: " + version.trim());
    }
  }

  /**
   * Validates the request identity.
   *
   * @param secret shared internal HMAC secret
   * @param version value of {@code X-IPX-Signature-Version}
   * @param tenantId value of {@code X-IPX-Tenant-ID}
   * @param userId value of {@code X-IPX-User-ID}
   * @param agentId value of {@code X-IPX-Agent-ID}
   * @param approvalId value of {@code X-IPX-Approval-ID}, may be empty
   * @param timestamp value of {@code X-IPX-Timestamp}
   * @param nonce value of {@code X-IPX-Nonce}
   * @param signature value of {@code X-IPX-Signature}
   * @param method HTTP method
   * @param path request path
   * @param body raw request body
   * @return the verified identity
   */
  public Identity verify(
      String secret,
      String version,
      String tenantId,
      String userId,
      String agentId,
      String approvalId,
      String timestamp,
      String nonce,
      String signature,
      String method,
      String path,
      byte[] body) {
    if (!SIGNATURE_VERSION.equals(version)) {
      throw new UnauthorizedException("unsupported signature version, expected " + SIGNATURE_VERSION);
    }
    if (isBlank(tenantId) || isBlank(userId) || isBlank(agentId) || isBlank(timestamp) || isBlank(nonce)) {
      throw new UnauthorizedException("missing identity context");
    }
    long parsed;
    try {
      parsed = Long.parseLong(timestamp.trim());
    } catch (NumberFormatException error) {
      throw new UnauthorizedException("invalid timestamp");
    }
    long skew = Math.abs(System.currentTimeMillis() / 1000L - parsed);
    if (skew > CLOCK_SKEW_SECONDS) {
      throw new UnauthorizedException("request timestamp outside the allowed window");
    }
    if (isBlank(secret)) {
      throw new UnauthorizedException("IPX_INTERNAL_HMAC_SECRET is not configured");
    }
    String expected = sign(secret, tenantId, userId, agentId, approvalId, timestamp, nonce, method, path, body);
    if (!MessageDigest.isEqual(
        expected.getBytes(StandardCharsets.UTF_8),
        (signature == null ? "" : signature.trim().toLowerCase()).getBytes(StandardCharsets.UTF_8))) {
      throw new UnauthorizedException("invalid internal signature");
    }
    return new Identity(tenantId, userId, agentId, approvalId == null ? "" : approvalId);
  }

  /** Builds the canonical context string covered by the signature. */
  public static String canonicalContext(
      String tenantId,
      String userId,
      String agentId,
      String approvalId,
      String timestamp,
      String nonce,
      String method,
      String path,
      byte[] body) {
    return String.join(
        "\n",
        SIGNATURE_VERSION,
        tenantId,
        userId,
        agentId,
        approvalId == null ? "" : approvalId,
        timestamp,
        nonce,
        method.toUpperCase(),
        path,
        sha256Hex(body));
  }

  /** Signs the canonical context with HMAC-SHA256. */
  public static String sign(
      String secret,
      String tenantId,
      String userId,
      String agentId,
      String approvalId,
      String timestamp,
      String nonce,
      String method,
      String path,
      byte[] body) {
    String canonical =
        canonicalContext(tenantId, userId, agentId, approvalId, timestamp, nonce, method, path, body);
    try {
      Mac mac = Mac.getInstance("HmacSHA256");
      mac.init(new SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
      return HexFormat.of().formatHex(mac.doFinal(canonical.getBytes(StandardCharsets.UTF_8)));
    } catch (Exception error) {
      throw new IllegalStateException("unable to sign the MCP context", error);
    }
  }

  private static String sha256Hex(byte[] payload) {
    try {
      MessageDigest digest = MessageDigest.getInstance("SHA-256");
      return HexFormat.of().formatHex(digest.digest(payload));
    } catch (NoSuchAlgorithmException error) {
      throw new IllegalStateException("SHA-256 is unavailable", error);
    }
  }

  private static boolean isBlank(String value) {
    return value == null || value.trim().isEmpty();
  }
}
