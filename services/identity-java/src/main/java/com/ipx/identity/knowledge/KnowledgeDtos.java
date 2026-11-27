package com.ipx.identity.knowledge;

import jakarta.validation.constraints.*;

public final class KnowledgeDtos {
    private KnowledgeDtos() {}
    public record BaseRequest(@NotBlank @Size(min=2,max=200) String name,@Size(max=2000) String description) {}
    public record MemberRequest(@Email String email,@Pattern(regexp="viewer|editor|admin") String accessLevel) {}
    public record DocumentRequest(@NotBlank @Size(max=512) String filename,@NotBlank String mediaType,
        @NotBlank String objectKey,@NotBlank @Pattern(regexp="[a-fA-F0-9]{64}") String sha256,@PositiveOrZero long byteSize) {}
    public record BaseView(String id,String name,String description,String createdAt) {}
}
