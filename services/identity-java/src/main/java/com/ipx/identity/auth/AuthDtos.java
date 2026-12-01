package com.ipx.identity.auth;

import jakarta.validation.constraints.Email;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;

public final class AuthDtos {
    private AuthDtos() {}
    public record RegisterRequest(@NotBlank @Size(min=2,max=200) String tenantName,
      @NotBlank @Size(min=2,max=120) String tenantSlug, @NotBlank @Size(max=160) String name,
      @Email @Size(max=254) String email, @Size(min=12,max=200) String password) {}
    public record LoginRequest(@NotBlank String tenantSlug, @Email String email, @NotBlank String password) {}
    public record RefreshRequest(@NotBlank String refreshToken) {}
    /** 已登录端生成的一次性手机配对码；code 只在这里出现一次。 */
    public record PairingCodeResponse(String code, java.time.Instant expiresAt, long expiresIn) {}
    public record PairingRedeemRequest(@NotBlank @Size(max=512) String code) {}
    public record TokenResponse(String accessToken, String refreshToken, String tokenType,
      long expiresIn, UserView user) {}
    /** Access token handed to a trusted internal service; no refresh session is created. */
    public record ServiceToken(String accessToken, String tokenType, long expiresIn) {}
    public record UserView(String id, String tenantId, String email, String name, java.util.List<String> roles, java.util.List<String> permissions) {}
}
