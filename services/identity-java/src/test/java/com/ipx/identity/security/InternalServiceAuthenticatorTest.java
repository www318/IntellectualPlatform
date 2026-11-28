package com.ipx.identity.security;

import static org.junit.jupiter.api.Assertions.*;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import org.junit.jupiter.api.Test;
import org.springframework.web.server.ResponseStatusException;

class InternalServiceAuthenticatorTest {
    private static final String SECRET = "unit-test-internal-hmac-secret";
    private final InternalServiceAuthenticator authenticator = new InternalServiceAuthenticator(SECRET);

    private static String signature(String timestamp, String... parts) {
        return InternalServiceAuthenticator.sign(SECRET.getBytes(StandardCharsets.UTF_8), timestamp, parts);
    }

    @Test void acceptsSignatureOverTimestampAndIdentifiers() {
        String timestamp = Long.toString(Instant.now().getEpochSecond());
        assertDoesNotThrow(() -> authenticator.verify(timestamp, signature(timestamp, "tenant-1", "user-1"), "tenant-1", "user-1"));
    }

    @Test void rejectsSignatureForDifferentIdentifiers() {
        String timestamp = Long.toString(Instant.now().getEpochSecond());
        String forged = signature(timestamp, "tenant-1", "user-1");
        ResponseStatusException error = assertThrows(ResponseStatusException.class,
            () -> authenticator.verify(timestamp, forged, "tenant-1", "user-2"));
        assertEquals(401, error.getStatusCode().value());
    }

    @Test void rejectsStaleTimestamp() {
        String stale = Long.toString(Instant.now().minusSeconds(InternalServiceAuthenticator.MAX_SKEW_SECONDS + 30).getEpochSecond());
        assertThrows(ResponseStatusException.class,
            () -> authenticator.verify(stale, signature(stale, "tenant-1", "user-1"), "tenant-1", "user-1"));
    }

    @Test void rejectsMissingHeaders() {
        assertThrows(ResponseStatusException.class, () -> authenticator.verify("", "", "tenant-1", "user-1"));
    }

    @Test void refusesToBootWithAShortSecret() {
        assertThrows(IllegalStateException.class, () -> new InternalServiceAuthenticator("too-short"));
    }
}
