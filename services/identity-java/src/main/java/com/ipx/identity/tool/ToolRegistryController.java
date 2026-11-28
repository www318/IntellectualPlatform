package com.ipx.identity.tool;

import static com.ipx.identity.tool.ToolDtos.*;
import com.ipx.identity.security.TenantContext;
import java.util.List;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.web.bind.annotation.*;
import jakarta.validation.Valid;

/**
 * REST surface of the enterprise tool registry.
 *
 * <pre>
 *   POST /api/v1/tools                          register an enterprise tool
 *   GET  /api/v1/tools                          list the tenant tools
 *   PUT  /api/v1/agents/{agentId}/tools/{id}    bind a tool to an Agent
 *   GET  /api/v1/mcp-endpoints                  endpoint inventory with health
 * </pre>
 */
@RestController @RequestMapping("/api/v1")
public class ToolRegistryController {
    private final ToolRegistryService registry; private final TenantContext context;

    public ToolRegistryController(ToolRegistryService registry, TenantContext context) {
        this.registry = registry; this.context = context;
    }

    @PostMapping("/tools") @ResponseStatus(HttpStatus.CREATED)
    public ToolView register(@AuthenticationPrincipal Jwt jwt, @Valid @RequestBody ToolRequest body) {
        return registry.register(context.tenantId(jwt), context.userId(jwt), body);
    }

    @GetMapping("/tools")
    public List<ToolView> list(@AuthenticationPrincipal Jwt jwt) {
        return registry.list(context.tenantId(jwt));
    }

    @PutMapping("/agents/{agentId}/tools/{toolId}") @ResponseStatus(HttpStatus.NO_CONTENT)
    public void bind(@AuthenticationPrincipal Jwt jwt, @PathVariable UUID agentId, @PathVariable UUID toolId,
                      @Valid @RequestBody(required = false) BindingRequest body) {
        Boolean enabled = body == null ? Boolean.TRUE : body.enabled();
        Boolean requiresApproval = body == null ? Boolean.FALSE : body.requiresApproval();
        registry.bind(context.tenantId(jwt), context.userId(jwt), agentId, toolId, enabled, requiresApproval);
    }

    @GetMapping("/mcp-endpoints")
    public List<EndpointView> endpoints(@AuthenticationPrincipal Jwt jwt) {
        return registry.listEndpoints(context.tenantId(jwt));
    }
}
