package com.ipx.identity.security;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.MessageDigest;
import java.time.Instant;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;

/**
 * Verifies the shared-HMAC handshake used when another IPX service asks the
 * identity service for a user token.
 *
 * The identity service is the only component that signs JWTs. Python workers
 * hold {@code IPX_INTERNAL_HMAC_SECRET} (the same secret the API and MCP
 * server already share) and prove their identity with it instead of embedding
 * a signing key.
 */
@Component
public class InternalServiceAuthenticator {
    /** Clock skew tolerated between the caller and this service. */
    static final long MAX_SKEW_SECONDS = 60;

    private final byte[] secret;

    @org.springframework.beans.factory.annotation.Autowired
    public InternalServiceAuthenticator(
            @Value("${ipx.internal.hmac-secret:${IPX_INTERNAL_HMAC_SECRET:}}") String secret,
            @Value("${IPX_INTERNAL_HMAC_SECRET_FILE:}") String secretFile) {
        this(resolveSecret(secret, secretFile));
    }

    public InternalServiceAuthenticator(String secret) {
        byte[] bytes = secret == null ? new byte[0] : secret.getBytes(StandardCharsets.UTF_8);
        if (bytes.length < 16) {
            // Fail closed: booting without the secret would either reject every
            // caller or, worse, accept unsigned ones.
            throw new IllegalStateException("IPX_INTERNAL_HMAC_SECRET must be at least 16 characters");
        }
        this.secret = bytes;
    }

    private static String resolveSecret(String secret, String secretFile) {
        if (secretFile != null && !secretFile.isBlank()) {
            try {
                String fromFile = Files.readString(Path.of(secretFile)).trim();
                if (!fromFile.isEmpty()) return fromFile;
            } catch (IOException error) {
                throw new IllegalStateException("IPX_INTERNAL_HMAC_SECRET_FILE could not be read", error);
            }
        }
        return secret == null ? "" : secret.trim();
    }

    public void verify(String timestamp, String signature, String... parts) {
        if (timestamp == null || signature == null || timestamp.isBlank() || signature.isBlank()) {
            throw unauthorized("Missing service signature headers");
        }
        long supplied;
        try {
            supplied = Long.parseLong(timestamp.trim());
        } catch (NumberFormatException error) {
            throw unauthorized("Invalid service timestamp");
        }
        if (Math.abs(Instant.now().getEpochSecond() - supplied) > MAX_SKEW_SECONDS) {
            throw unauthorized("Service signature timestamp is outside the allowed window");
        }
        byte[] expected = sign(secret, timestamp.trim(), parts).getBytes(StandardCharsets.UTF_8);
        byte[] actual = signature.trim().toLowerCase().getBytes(StandardCharsets.UTF_8);
        if (!MessageDigest.isEqual(expected, actual)) {
            throw unauthorized("Invalid service signature");
        }
    }

    /** {@code hex(hmac_sha256(secret, timestamp + "." + parts...))} */
    static String sign(byte[] secret, String timestamp, String... parts) {
        StringBuilder payload = new StringBuilder(timestamp);
        for (String part : parts) {
            payload.append('.').append(part == null ? "" : part);
        }
        try {
            Mac mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(secret, "HmacSHA256"));
            byte[] digest = mac.doFinal(payload.toString().getBytes(StandardCharsets.UTF_8));
            return java.util.HexFormat.of().formatHex(digest);
        } catch (Exception error) {
            throw new IllegalStateException("HmacSHA256 is unavailable", error);
        }
    }

    private static ResponseStatusException unauthorized(String reason) {
        return new ResponseStatusException(HttpStatus.UNAUTHORIZED, reason);
    }
}
