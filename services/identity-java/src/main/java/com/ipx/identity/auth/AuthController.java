package com.ipx.identity.auth;

import static com.ipx.identity.auth.AuthDtos.*;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.context.request.WebRequest;
import jakarta.validation.Valid;
import com.ipx.identity.security.TenantContext;

@RestController
@RequestMapping("/api/v1/auth")
public class AuthController {
    private final AuthService auth;
    private final TenantContext tenants;
    public AuthController(AuthService auth,TenantContext tenants){this.auth=auth;this.tenants=tenants;}
    @PostMapping("/register") @ResponseStatus(HttpStatus.CREATED)
    public TokenResponse register(@Valid @RequestBody RegisterRequest request){return auth.register(request);}
    @PostMapping("/login")
    public TokenResponse login(@Valid @RequestBody LoginRequest request,WebRequest web){return auth.login(request,web.getHeader("X-Forwarded-For"));}
    @PostMapping("/refresh")
    public TokenResponse refresh(@Valid @RequestBody RefreshRequest request){return auth.refresh(request.refreshToken());}
    @PostMapping("/logout") @ResponseStatus(HttpStatus.NO_CONTENT)
    public void logout(@AuthenticationPrincipal Jwt jwt,@RequestBody(required=false) RefreshRequest request){auth.logout(tenants.tenantId(jwt),tenants.userId(jwt),request==null?null:request.refreshToken());}
    @PostMapping("/pairing-codes")
    public PairingCodeResponse createPairingCode(@AuthenticationPrincipal Jwt jwt,WebRequest web){
        return auth.createPairing(tenants.tenantId(jwt),tenants.userId(jwt),web.getHeader("X-Forwarded-For"));
    }
    @PostMapping("/pairing-codes/redeem")
    public TokenResponse redeemPairingCode(@Valid @RequestBody PairingRedeemRequest request,WebRequest web){
        return auth.redeemPairing(request.code(),web.getHeader("X-Forwarded-For"));
    }
    @GetMapping("/me")
    public UserView me(@AuthenticationPrincipal Jwt jwt){return auth.me(tenants.tenantId(jwt),tenants.userId(jwt));}
}
