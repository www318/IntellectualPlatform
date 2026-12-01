package com.ipx.identity.auth;

import static com.ipx.identity.auth.AuthDtos.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.sql.Timestamp;
import java.time.Duration;
import java.time.Instant;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.security.oauth2.jwt.JwtClaimsSet;
import org.springframework.security.oauth2.jwt.JwtEncoder;
import org.springframework.security.oauth2.jwt.JwtEncoderParameters;
import org.springframework.security.oauth2.jose.jws.MacAlgorithm;
import org.springframework.security.oauth2.jwt.JwsHeader;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;
import com.ipx.identity.security.TenantContext;

@Service
public class AuthService {
    private final JdbcTemplate jdbc;
    private final PasswordEncoder passwords;
    private final JwtEncoder jwtEncoder;
    private final TenantContext tenantContext;
    private final Duration accessTtl;
    private final Duration refreshTtl;
    private final Duration pairingTtl;
    private final String issuer;
    private final SecureRandom random = new SecureRandom();

    public AuthService(JdbcTemplate jdbc, PasswordEncoder passwords, JwtEncoder jwtEncoder,
            TenantContext tenantContext, @Value("${ipx.jwt.access-ttl:PT15M}") Duration accessTtl,
            @Value("${ipx.jwt.refresh-ttl:P30D}") Duration refreshTtl,
            @Value("${ipx.pairing.ttl:PT2M}") Duration pairingTtl,
            @Value("${ipx.jwt.issuer:http://localhost:8081}") String issuer) {
        this.jdbc=jdbc; this.passwords=passwords; this.jwtEncoder=jwtEncoder;
        this.tenantContext=tenantContext; this.accessTtl=accessTtl; this.refreshTtl=refreshTtl;
        this.pairingTtl=pairingTtl; this.issuer=issuer;
    }

    @Transactional
    public TokenResponse register(RegisterRequest request) {
        UUID tenantId=UUID.randomUUID(), userId=UUID.randomUUID(), roleId=UUID.randomUUID();
        try {
            jdbc.update("INSERT INTO tenants(id,name,slug) VALUES(?,?,?)", tenantId, request.tenantName(), request.tenantSlug().toLowerCase());
            tenantContext.set(tenantId);
            jdbc.update("INSERT INTO users(id,tenant_id,email,display_name,password_hash) VALUES(?,?,?,?,?)",
                userId,tenantId,request.email().toLowerCase(),request.name(),passwords.encode(request.password()));
            jdbc.update("INSERT INTO roles(id,tenant_id,name,is_system) VALUES(?,?,'admin',true)",roleId,tenantId);
            jdbc.update("INSERT INTO user_roles(tenant_id,user_id,role_id) VALUES(?,?,?)",tenantId,userId,roleId);
            jdbc.update("INSERT INTO role_permissions(role_id,permission_id) SELECT ?,id FROM permissions", roleId);
            audit(tenantId,userId,"tenant.register","tenant",tenantId.toString());
        } catch (org.springframework.dao.DuplicateKeyException e) {
            throw new ResponseStatusException(HttpStatus.CONFLICT,"Tenant slug is already registered");
        }
        return issue(tenantId,userId,request.email().toLowerCase(),request.name());
    }

    @Transactional(noRollbackFor=ResponseStatusException.class)
    public TokenResponse login(LoginRequest request, String sourceIp) {
        var tenant=jdbc.query("SELECT id FROM tenants WHERE slug=? AND status='active'",(rs,n)->UUID.fromString(rs.getString(1)),request.tenantSlug().toLowerCase());
        if(tenant.isEmpty()) { recordAttempt(request.tenantSlug(),request.email(),false,sourceIp); throw unauthorized(); }
        UUID tenantId=tenant.get(0); tenantContext.set(tenantId);
        var rows=jdbc.query("SELECT id,tenant_id,email,display_name,password_hash,status FROM users WHERE tenant_id=? AND lower(email)=lower(?)",(rs,n)->Map.<String,Object>of(
            "id",UUID.fromString(rs.getString("id")),"tenant",UUID.fromString(rs.getString("tenant_id")),"email",rs.getString("email"),"name",rs.getString("display_name"),"password",rs.getString("password_hash"),"status",rs.getString("status")),tenantId,request.email());
        if(rows.isEmpty() || !"active".equals(rows.get(0).get("status")) || !passwords.matches(request.password(),(String)rows.get(0).get("password"))) {
            recordAttempt(request.tenantSlug(),request.email(),false,sourceIp); throw unauthorized();
        }
        Map<String,Object> user=rows.get(0); UUID userId=(UUID)user.get("id");
        recordAttempt(request.tenantSlug(),request.email(),true,sourceIp);
        audit(tenantId,userId,"auth.login","user",userId.toString());
        return issue(tenantId,userId,(String)user.get("email"),(String)user.get("name"));
    }

    @Transactional(noRollbackFor=ResponseStatusException.class)
    public TokenResponse refresh(String refreshToken) {
        UUID tenantId=parseTenant(refreshToken); tenantContext.set(tenantId);
        String hash=sha256(refreshToken);
        var rows=jdbc.query("SELECT id,user_id,family_id,expires_at,consumed_at,revoked_at FROM refresh_sessions WHERE tenant_id=? AND token_hash=? FOR UPDATE",
            (rs,n)->Map.<String,Object>of("id",UUID.fromString(rs.getString("id")),"user",UUID.fromString(rs.getString("user_id")),"family",UUID.fromString(rs.getString("family_id")),"expires",rs.getTimestamp("expires_at").toInstant(),"consumed",rs.getTimestamp("consumed_at")!=null,"revoked",rs.getTimestamp("revoked_at")!=null),tenantId,hash);
        if(rows.isEmpty()) throw unauthorized();
        Map<String,Object> row=rows.get(0); UUID userId=(UUID)row.get("user");
        if(Boolean.TRUE.equals(row.get("consumed")) || Boolean.TRUE.equals(row.get("revoked"))) {
            jdbc.update("UPDATE refresh_sessions SET revoked_at=now() WHERE tenant_id=? AND family_id=?",tenantId,row.get("family"));
            audit(tenantId,userId,"auth.refresh_replay","refresh_session",row.get("id").toString());
            throw unauthorized();
        }
        if(((Instant)row.get("expires")).isBefore(Instant.now())) throw unauthorized();
        jdbc.update("UPDATE refresh_sessions SET consumed_at=now() WHERE id=?",row.get("id"));
        var user=loadUser(tenantId,userId);
        return issue(tenantId,userId,user.email(),user.name(),(UUID)row.get("family"));
    }

    /**
     * 已登录端签发一次性手机配对码。
     *
     * 同一用户同时只保留最新一张二维码：重新生成会让旧码立即失效，避免桌面上
     * 残留的旧二维码在有效期内仍可被兑换。
     */
    @Transactional
    public PairingCodeResponse createPairing(UUID tenantId, UUID userId, String sourceIp) {
        tenantContext.set(tenantId);
        loadUser(tenantId,userId);
        Instant now=Instant.now();
        jdbc.update("UPDATE pairing_grants SET consumed_at=now() WHERE tenant_id=? AND user_id=? AND consumed_at IS NULL",tenantId,userId);
        jdbc.update("DELETE FROM pairing_grants WHERE tenant_id=? AND user_id=? AND created_at < now() - interval '7 days'",tenantId,userId);
        byte[] bytes=new byte[32]; random.nextBytes(bytes);
        String code=tenantId+"."+Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
        jdbc.update("INSERT INTO pairing_grants(tenant_id,user_id,code_hash,expires_at,created_ip) VALUES(?,?,?,?,CAST(? AS inet))",
            tenantId,userId,sha256(code),Timestamp.from(now.plus(pairingTtl)),sourceIp(sourceIp));
        audit(tenantId,userId,"auth.pairing.create","user",userId.toString());
        return new PairingCodeResponse(code,now.plus(pairingTtl),pairingTtl.toSeconds());
    }

    /** 手机兑换配对码：单次有效，租户由码前缀决定，存在性与失败原因都不对外区分。 */
    @Transactional
    public TokenResponse redeemPairing(String code, String sourceIp) {
        UUID tenantId=parseTenant(code); tenantContext.set(tenantId);
        var rows=jdbc.query("SELECT id,user_id,expires_at,consumed_at FROM pairing_grants WHERE tenant_id=? AND code_hash=? FOR UPDATE",
            (rs,n)->Map.<String,Object>of("id",UUID.fromString(rs.getString("id")),"user",UUID.fromString(rs.getString("user_id")),
                "expires",rs.getTimestamp("expires_at").toInstant(),"consumed",rs.getTimestamp("consumed_at")!=null),tenantId,sha256(code));
        if(rows.isEmpty()) throw invalidPairing();
        Map<String,Object> row=rows.get(0);
        if(Boolean.TRUE.equals(row.get("consumed")) || ((Instant)row.get("expires")).isBefore(Instant.now())) throw invalidPairing();
        jdbc.update("UPDATE pairing_grants SET consumed_at=now(),consumed_ip=CAST(? AS inet) WHERE id=?",sourceIp(sourceIp),row.get("id"));
        UUID userId=(UUID)row.get("user");
        UserView user=loadUser(tenantId,userId);
        audit(tenantId,userId,"auth.pairing.redeem","user",userId.toString());
        return issue(tenantId,userId,user.email(),user.name());
    }

    @Transactional
    public void logout(UUID tenantId, UUID userId, String refreshToken) {
        tenantContext.set(tenantId);
        if(refreshToken!=null && !refreshToken.isBlank()) jdbc.update("UPDATE refresh_sessions SET revoked_at=now() WHERE tenant_id=? AND user_id=? AND token_hash=? AND revoked_at IS NULL",tenantId,userId,sha256(refreshToken));
        audit(tenantId,userId,"auth.logout","user",userId.toString());
    }

    @Transactional(readOnly=true)
    public UserView me(UUID tenantId, UUID userId) { tenantContext.set(tenantId); return loadUser(tenantId,userId); }

    /**
     * Mints a short-lived access token for a service acting on behalf of a user.
     *
     * Python workers (Feishu, approval smoke tests) never sign their own tokens:
     * they present a shared-HMAC signature and receive a token from here, so
     * claim shape and TTL stay in one place.
     */
    @Transactional(readOnly=true)
    public ServiceToken serviceToken(UUID tenantId,UUID userId) {
        tenantContext.set(tenantId);
        UserView user=loadUser(tenantId,userId);
        return new ServiceToken(encodeAccess(tenantId,userId,user.email(),user),"Bearer",accessTtl.toSeconds());
    }

    private TokenResponse issue(UUID tenantId,UUID userId,String email,String name) { return issue(tenantId,userId,email,name,UUID.randomUUID()); }
    private TokenResponse issue(UUID tenantId,UUID userId,String email,String name,UUID family) {
        tenantContext.set(tenantId);
        UserView user=loadUser(tenantId,userId);
        String access=encodeAccess(tenantId,userId,email,user);
        Instant now=Instant.now();
        byte[] bytes=new byte[32]; random.nextBytes(bytes);
        String refresh=tenantId+"."+Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
        jdbc.update("INSERT INTO refresh_sessions(tenant_id,user_id,token_hash,family_id,expires_at) VALUES(?,?,?,?,?)",tenantId,userId,sha256(refresh),family,Timestamp.from(now.plus(refreshTtl)));
        return new TokenResponse(access,refresh,"Bearer",accessTtl.toSeconds(),user);
    }

    /** Single place where an access token is encoded; every issuer goes through it. */
    private String encodeAccess(UUID tenantId,UUID userId,String email,UserView user) {
        Instant now=Instant.now();
        JwtClaimsSet claims=JwtClaimsSet.builder().issuer(issuer).issuedAt(now).expiresAt(now.plus(accessTtl)).subject(userId.toString()).claim("tenant_id",tenantId.toString()).claim("email",email).claim("roles",user.roles()).claim("permissions",user.permissions()).build();
        return jwtEncoder.encode(JwtEncoderParameters.from(JwsHeader.with(MacAlgorithm.HS256).build(),claims)).getTokenValue();
    }

    private UserView loadUser(UUID tenantId,UUID userId) {
        var rows=jdbc.query("SELECT id,tenant_id,email,display_name FROM users WHERE tenant_id=? AND id=? AND status='active'",(rs,n)->new UserView(rs.getString("id"),rs.getString("tenant_id"),rs.getString("email"),rs.getString("display_name"),List.of(),List.of()),tenantId,userId);
        if(rows.isEmpty()) throw unauthorized();
        List<String> roles=jdbc.query("SELECT r.name FROM user_roles ur JOIN roles r ON r.id=ur.role_id WHERE ur.tenant_id=? AND ur.user_id=? ORDER BY r.name",(rs,n)->rs.getString(1),tenantId,userId);
        List<String> permissions=jdbc.query("SELECT DISTINCT p.code FROM user_roles ur JOIN role_permissions rp ON rp.role_id=ur.role_id JOIN permissions p ON p.id=rp.permission_id WHERE ur.tenant_id=? AND ur.user_id=? ORDER BY p.code",(rs,n)->rs.getString(1),tenantId,userId);
        return new UserView(rows.get(0).id(),rows.get(0).tenantId(),rows.get(0).email(),rows.get(0).name(),roles,permissions);
    }
    private void recordAttempt(String slug,String email,boolean success,String ip) { jdbc.update("INSERT INTO login_attempts(tenant_slug,email,succeeded,source_ip) VALUES(?,?,?,CAST(? AS inet))",slug,email,success,ip==null?"127.0.0.1":ip); }
    private void audit(UUID tenant,UUID user,String action,String type,String id) { jdbc.update("INSERT INTO audit_logs(tenant_id,actor_user_id,action,resource_type,resource_id) VALUES(?,?,?,?,?)",tenant,user,action,type,id); }
    private static UUID parseTenant(String token) { try{return UUID.fromString(token.substring(0,token.indexOf('.')));}catch(Exception e){throw unauthorized();} }
    private static String sha256(String value) { try{return java.util.HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8)));}catch(Exception e){throw new IllegalStateException(e);} }
    /** 代理可能给出 `client, proxy` 列表；只取第一跳，非法值回退为本机。 */
    private static String sourceIp(String forwarded) {
        if(forwarded==null || forwarded.isBlank()) return "127.0.0.1";
        String first=forwarded.split(",")[0].trim();
        return first.matches("[0-9a-fA-F:.]+") ? first : "127.0.0.1";
    }
    private static ResponseStatusException unauthorized() { return new ResponseStatusException(HttpStatus.UNAUTHORIZED,"Invalid credentials or token"); }
    private static ResponseStatusException invalidPairing() { return new ResponseStatusException(HttpStatus.UNAUTHORIZED,"Invalid or expired pairing code"); }
}
