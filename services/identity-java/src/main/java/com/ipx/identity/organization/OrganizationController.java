package com.ipx.identity.organization;

import static com.ipx.identity.organization.OrganizationDtos.*;
import com.ipx.identity.security.TenantContext;
import java.util.List;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.web.bind.annotation.*;
import jakarta.validation.Valid;

@RestController
@RequestMapping("/api/v1/organizations")
public class OrganizationController {
    private final OrganizationService organizations;
    private final TenantContext context;
    public OrganizationController(OrganizationService organizations,TenantContext context){this.organizations=organizations;this.context=context;}
    @GetMapping public List<OrgView> list(@AuthenticationPrincipal Jwt jwt){return organizations.list(context.tenantId(jwt));}
    @PostMapping @ResponseStatus(HttpStatus.CREATED)
    public OrgView create(@AuthenticationPrincipal Jwt jwt,@Valid @RequestBody OrganizationRequest body){return organizations.create(context.tenantId(jwt),context.userId(jwt),body);}
    @PostMapping("/{orgId}/departments") @ResponseStatus(HttpStatus.CREATED)
    public DepartmentView createDepartment(@AuthenticationPrincipal Jwt jwt,@PathVariable UUID orgId,@Valid @RequestBody DepartmentRequest body){return organizations.createDepartment(context.tenantId(jwt),context.userId(jwt),orgId,body);}
    @GetMapping("/{orgId}/departments/tree")
    public List<DepartmentView> tree(@AuthenticationPrincipal Jwt jwt,@PathVariable UUID orgId){return organizations.tree(context.tenantId(jwt),orgId);}
    @PutMapping("/departments/{departmentId}/members") @ResponseStatus(HttpStatus.NO_CONTENT)
    public void addMember(@AuthenticationPrincipal Jwt jwt,@PathVariable UUID departmentId,@Valid @RequestBody MemberRequest body){organizations.addMember(context.tenantId(jwt),context.userId(jwt),departmentId,body.email(),body.role());}
    @DeleteMapping("/departments/{departmentId}/members/{userId}") @ResponseStatus(HttpStatus.NO_CONTENT)
    public void removeMember(@AuthenticationPrincipal Jwt jwt,@PathVariable UUID departmentId,@PathVariable UUID userId){organizations.removeMember(context.tenantId(jwt),context.userId(jwt),departmentId,userId);}
}
