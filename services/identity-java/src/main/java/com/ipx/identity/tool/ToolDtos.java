package com.ipx.identity.tool;

import com.fasterxml.jackson.databind.JsonNode;
import jakarta.validation.constraints.Max;
import jakarta.validation.constraints.Min;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import jakarta.validation.constraints.Pattern;
import jakarta.validation.constraints.Size;
import java.time.Instant;
import java.util.List;
import java.util.UUID;

/** Payloads and views of the enterprise tool registry (WP11.4). */
public final class ToolDtos {
    private ToolDtos() {}

    /**
     * Registration payload of one enterprise tool.
     *
     * <p>{@code mcpServerUrl} points at the MCP server that implements the
     * tool; {@code authSecretRef} is the *name* of an environment variable,
     * never a secret value.
     */
    public record ToolRequest(
        @NotBlank @Size(max = 200) String toolName,
        @NotBlank @Pattern(regexp = "\\d+\\.\\d+\\.\\d+") String version,
        @Size(max = 1000) String description,
        @NotNull JsonNode inputSchema,
        @NotBlank @Pattern(regexp = "REMOTE|BUILTIN") String executionMode,
        @NotBlank @Pattern(regexp = "LOW|MEDIUM|HIGH|CRITICAL") String riskLevel,
        @Size(max = 2048) String mcpServerUrl,
        @Size(max = 200) String remoteToolName,
        @Size(max = 160) String authSecretRef,
        @Size(max = 128) String mcpServerName,
        @Min(1000) @Max(120000) Integer timeoutMs) {}

    /** Tool binding payload. */
    public record BindingRequest(Boolean enabled, Boolean requiresApproval) {}

    /** A registered tool. */
    public record ToolView(
        UUID id,
        UUID tenantId,
        String name,
        String version,
        String description,
        JsonNode inputSchema,
        String transport,
        UUID serverId,
        String remoteName,
        String executionMode,
        String riskLevel,
        boolean enabled,
        int timeoutMs,
        Instant createdAt) {}

    /** A registered MCP endpoint including its health state. */
    public record EndpointView(
        UUID id,
        String name,
        String endpointUrl,
        boolean credentialConfigured,
        String protocolVersion,
        String healthStatus,
        Instant lastCheckedAt,
        String lastError,
        int consecutiveFailures,
        Instant circuitOpenUntil,
        List<String> discoveredTools) {}
}
