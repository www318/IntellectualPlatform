package com.ipx.identity.organization;

import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import java.util.UUID;

public final class OrganizationDtos {
    private OrganizationDtos() {}
    public record OrganizationRequest(@NotBlank @Size(min=2,max=200) String name) {}
    public record DepartmentRequest(@NotBlank @Size(min=2,max=200) String name, UUID parentDepartmentId) {}
    public record MemberRequest(@NotBlank String email, @NotBlank String role) {}
    public record OrgView(UUID id,String name) {}
    public record DepartmentView(UUID id,UUID organizationId,UUID parentDepartmentId,String name,int depth) {}
}
