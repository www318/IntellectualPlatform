package com.ipx.identity.auth;

import com.ipx.identity.security.InternalServiceAuthenticator;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;

/**
 * Service-to-service token exchange.
 *
 * Callers authenticate with the platform-wide internal HMAC secret, never with
 * a user password or a signing key, and receive a normal access token for the
 * user they name. Reachable only inside the private network.
 */
@RestController
@RequestMapping("/api/v1/internal")
public class InternalTokenController {
    private final AuthService auth;
    private final InternalServiceAuthenticator authenticator;

    public InternalTokenController(AuthService auth, InternalServiceAuthenticator authenticator) {
        this.auth = auth;
        this.authenticator = authenticator;
    }

    public record TokenRequest(@NotBlank String tenantId, @NotBlank String userId) {}

    @PostMapping("/tokens")
    public AuthDtos.ServiceToken issue(
            @RequestHeader("X-IPX-Service-Timestamp") String timestamp,
            @RequestHeader("X-IPX-Service-Signature") String signature,
            @Valid @RequestBody TokenRequest body) {
        authenticator.verify(timestamp, signature, body.tenantId(), body.userId());
        try {
            return auth.serviceToken(UUID.fromString(body.tenantId()), UUID.fromString(body.userId()));
        } catch (IllegalArgumentException error) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "tenantId and userId must be UUIDs");
        }
    }
}
