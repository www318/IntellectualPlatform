package com.ipx.identity.security;

import static org.junit.jupiter.api.Assertions.*;
import java.time.Instant;
import org.junit.jupiter.api.Test;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.security.oauth2.jwt.JwtClaimsSet;
import org.springframework.security.oauth2.jwt.JwtEncoderParameters;
import org.springframework.security.oauth2.jwt.JwsHeader;
import org.springframework.security.oauth2.jose.jws.MacAlgorithm;
import org.springframework.security.oauth2.jwt.Jwt;

class SecurityConfigTest {
    private final SecurityConfig config = new SecurityConfig();

    @Test void bcryptVerifiesOnlyMatchingPassword() {
        var encoder = config.passwordEncoder();
        String hash = encoder.encode("correct horse battery staple");
        assertTrue(encoder.matches("correct horse battery staple", hash));
        assertFalse(encoder.matches("wrong password", hash));
        assertTrue(hash.startsWith("$2a$12$"));
    }

    @Test void issuedJwtCanBeVerifiedAndCarriesTenantClaim() {
        var key = config.jwtSecretKey("a-secret-key-that-is-at-least-32-bytes-long");
        var encoder = config.jwtEncoder(key);
        var decoder = config.jwtDecoder(key);
        String token = encoder.encode(JwtEncoderParameters.from(JwsHeader.with(MacAlgorithm.HS256).build(), JwtClaimsSet.builder()
            .subject("user-1").issuedAt(Instant.now()).expiresAt(Instant.now().plusSeconds(60))
            .claim("tenant_id", "tenant-a").build())).getTokenValue();
        assertEquals("tenant-a", decoder.decode(token).getClaimAsString("tenant_id"));
        assertThrows(IllegalStateException.class, () -> config.jwtSecretKey("short"));
    }

    @Test void permissionClaimsBecomeMethodSecurityAuthorities() {
        var converter = config.jwtAuthenticationConverter();
        var jwt = Jwt.withTokenValue("token").header("alg", "HS256").claim("sub", "user-1")
            .claim("permissions", java.util.List.of("identity:read", "audit:read")).build();
        var authentication = converter.convert(jwt);
        assertNotNull(authentication);
        assertTrue(authentication.getAuthorities().stream().anyMatch(a -> a.getAuthority().equals("identity:read")));
        assertFalse(authentication.getAuthorities().stream().anyMatch(a -> a.getAuthority().equals("identity:write")));
    }
}
