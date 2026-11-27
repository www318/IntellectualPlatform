package com.ipx.identity.security;

import java.util.UUID;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.stereotype.Component;

@Component
public class TenantContext {
    private final JdbcTemplate jdbc;
    public TenantContext(JdbcTemplate jdbc) { this.jdbc = jdbc; }
    public UUID tenantId(Jwt jwt) { return UUID.fromString(jwt.getClaimAsString("tenant_id")); }
    public UUID userId(Jwt jwt) { return UUID.fromString(jwt.getSubject()); }
    public void set(UUID tenantId) { jdbc.queryForObject("select set_config('app.tenant_id', ?, true)", String.class, tenantId.toString()); }
}
