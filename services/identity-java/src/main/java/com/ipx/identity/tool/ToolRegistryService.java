package com.ipx.identity.tool;

import static com.ipx.identity.tool.ToolDtos.*;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.ipx.identity.security.TenantContext;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.Instant;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

/**
 * The enterprise tool registry (WP11.4).
 *
 * <p>Java owns the tool *metadata*: what a tool is, which version is live,
 * which MCP endpoint implements it and which risk level it carries. The
 * implementation itself stays in the remote MCP server, which may be written
 * in any language.
 *
 * <p>Version handling follows the Python adapter: registering a changed
 * schema creates a new version and migrates the Agent bindings, and the
 * previous version is disabled rather than deleted, so the audit trail of what
 * actually ran stays intact.
 */
@Service
public class ToolRegistryService {
    private final JdbcTemplate jdbc;
    private final TenantContext context;
    private final ObjectMapper mapper = new ObjectMapper();

    public ToolRegistryService(JdbcTemplate jdbc, TenantContext context) {
        this.jdbc = jdbc;
        this.context = context;
    }

    /** Allowed MCP hosts, configured through {@code IPX_TOOLS_ALLOWED_HOSTS}. */
    private String allowedHosts() {
        String value = System.getenv("IPX_TOOLS_ALLOWED_HOSTS");
        return value == null ? "" : value;
    }

    /**
     * Registers an enterprise tool, creating the endpoint when it is new.
     *
     * @return the registered tool view
     */
    @Transactional
    public ToolView register(UUID tenantId, UUID userId, ToolRequest request) {
        context.set(tenantId);
        EndpointValidator.validateInputSchema(request.inputSchema());
        UUID serverId = null;
        if ("REMOTE".equals(request.executionMode())) {
            if (request.mcpServerUrl() == null || request.mcpServerUrl().isBlank()) {
                throw new EndpointValidator.ValidationException("mcpServerUrl is required for REMOTE tools");
            }
            EndpointValidator.validateEndpointUrl(request.mcpServerUrl(), allowedHosts());
            if (request.authSecretRef() != null && !request.authSecretRef().isBlank()
                && !request.authSecretRef().matches("[A-Z][A-Z0-9_]*")) {
                throw new EndpointValidator.ValidationException("authSecretRef must be an environment variable name");
            }
            serverId = resolveServer(tenantId, request);
        }

        String name = request.toolName().trim();
        String version = request.version().trim();
        JsonNode schema = request.inputSchema();
        String schemaJson = schema.toString();
        String description = request.description() == null ? "" : request.description();

        UUID existingId = jdbc.query(
            "SELECT id FROM tool_definitions WHERE tenant_id=? AND name=? AND version=?",
            (rs, n) -> rs.getObject("id", UUID.class), tenantId, name, version)
            .stream().findFirst().orElse(null);
        if (existingId != null) {
            throw new IllegalStateException("Tool " + name + " version " + version + " is already registered");
        }

        // A changed schema under the same name is a new version: disable the
        // previous one and move the Agent bindings across.
        List<UUID> previous = jdbc.query(
            "SELECT id FROM tool_definitions WHERE tenant_id=? AND name=? AND enabled=true ORDER BY created_at",
            (rs, n) -> rs.getObject("id", UUID.class), tenantId, name);
        UUID toolId = UUID.randomUUID();
        jdbc.update(
            "INSERT INTO tool_definitions(id,tenant_id,name,version,description,input_schema_json,transport,server_id,"
            + "remote_name,execution_mode,risk_level,enabled,timeout_ms) "
            + "VALUES(?,?,?,?,?,?,?,?,?,?,?,true,?)",
            toolId, tenantId, name, version, description, schemaJson,
            serverId == null ? "builtin" : "mcp", serverId,
            request.remoteToolName() == null ? "" : request.remoteToolName(),
            request.executionMode(), request.riskLevel(),
            request.timeoutMs() == null ? 30000 : request.timeoutMs());
        for (UUID oldId : previous) {
            jdbc.update("UPDATE tool_definitions SET enabled=false WHERE id=?", oldId);
            jdbc.update(
                "INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled,requires_approval) "
                + "SELECT gen_random_uuid(),tenant_id,agent_id,?,enabled,requires_approval "
                + "FROM agent_tool_bindings WHERE tool_id=? ON CONFLICT(agent_id,tool_id) DO NOTHING",
                toolId, oldId);
        }
        audit(tenantId, userId, "tool.registered", toolId, name + ":" + version);
        return load(tenantId, toolId);
    }

    /** Lists the tenant tools, newest version first. */
    @Transactional(readOnly=true)
    public List<ToolView> list(UUID tenantId) {
        context.set(tenantId);
        return jdbc.query(
            "SELECT id,tenant_id,name,version,description,input_schema_json,transport,server_id,remote_name,"
            + "execution_mode,risk_level,enabled,timeout_ms,created_at FROM tool_definitions "
            + "WHERE tenant_id=? ORDER BY name,version",
            (rs, n) -> mapTool(rs), tenantId);
    }

    /** Reads one tool, scoped to the tenant. */
    @Transactional(readOnly=true)
    public ToolView load(UUID tenantId, UUID toolId) {
        context.set(tenantId);
        List<ToolView> rows = jdbc.query(
            "SELECT id,tenant_id,name,version,description,input_schema_json,transport,server_id,remote_name,"
            + "execution_mode,risk_level,enabled,timeout_ms,created_at FROM tool_definitions "
            + "WHERE tenant_id=? AND id=?",
            (rs, n) -> mapTool(rs), tenantId, toolId);
        if (rows.isEmpty()) {
            throw new IllegalArgumentException("Tool not found");
        }
        return rows.get(0);
    }

    /**
     * Binds a tool to an Agent.
     *
     * @param enabled whether the Agent may call the tool
     * @param requiresApproval whether the call must pass the approval gate
     */
    @Transactional
    public void bind(UUID tenantId, UUID userId, UUID agentId, UUID toolId, Boolean enabled, Boolean requiresApproval) {
        context.set(tenantId);
        Integer agentCount = jdbc.queryForObject("SELECT count(*) FROM agent_definitions WHERE tenant_id=? AND id=?",
            Integer.class, tenantId, agentId);
        Integer toolCount = jdbc.queryForObject("SELECT count(*) FROM tool_definitions WHERE tenant_id=? AND id=?",
            Integer.class, tenantId, toolId);
        if (agentCount == null || agentCount == 0) {
            throw new IllegalArgumentException("Agent not found");
        }
        if (toolCount == null || toolCount == 0) {
            throw new IllegalArgumentException("Tool not found");
        }
        jdbc.update(
            "INSERT INTO agent_tool_bindings(id,tenant_id,agent_id,tool_id,enabled,requires_approval) "
            + "VALUES(gen_random_uuid(),?,?,?,?,?) ON CONFLICT(agent_id,tool_id) "
            + "DO UPDATE SET enabled=excluded.enabled,requires_approval=excluded.requires_approval",
            tenantId, agentId, toolId,
            enabled == null || enabled,
            requiresApproval != null && requiresApproval);
        audit(tenantId, userId, "tool.bound", toolId, "agent=" + agentId);
    }

    /** Lists the MCP endpoints of a tenant together with their health state. */
    @Transactional(readOnly=true)
    public List<EndpointView> listEndpoints(UUID tenantId) {
        context.set(tenantId);
        return jdbc.query(
            "SELECT id,name,endpoint_url,auth_env,protocol_version,endpoint_health_status,endpoint_last_checked_at,"
            + "endpoint_last_error,endpoint_consecutive_failures,endpoint_circuit_open_until,endpoint_discovered_tools "
            + "FROM mcp_servers WHERE tenant_id=? ORDER BY name",
            (rs, n) -> {
                List<String> tools = new ArrayList<>();
                try {
                    JsonNode discovered = mapper.readTree(rs.getString("endpoint_discovered_tools"));
                    if (discovered != null && discovered.isArray()) {
                        discovered.forEach(node -> {
                            JsonNode name = node.path("name");
                            if (!name.isMissingNode()) {
                                tools.add(name.asText());
                            }
                        });
                    }
                } catch (Exception ignored) {
                    // A malformed discovery payload must not break the inventory.
                }
                return new EndpointView(
                    rs.getObject("id", UUID.class), rs.getString("name"), rs.getString("endpoint_url"),
                    !rs.getString("auth_env").isBlank(), rs.getString("protocol_version"),
                    rs.getString("endpoint_health_status"),
                    rs.getTimestamp("endpoint_last_checked_at") == null ? null
                        : rs.getTimestamp("endpoint_last_checked_at").toInstant(),
                    rs.getString("endpoint_last_error"), rs.getInt("endpoint_consecutive_failures"),
                    rs.getTimestamp("endpoint_circuit_open_until") == null ? null
                        : rs.getTimestamp("endpoint_circuit_open_until").toInstant(),
                    tools);
            }, tenantId);
    }

    /** Creates or reuses the endpoint row for a remote tool. */
    private UUID resolveServer(UUID tenantId, ToolRequest request) {
        String name = request.mcpServerName() == null || request.mcpServerName().isBlank()
            ? EndpointValidator.deriveServerName(request.mcpServerUrl())
            : request.mcpServerName().trim().toLowerCase().replaceAll("[^a-z0-9_-]+", "-");
        List<UUID> existing = jdbc.query(
            "SELECT id FROM mcp_servers WHERE tenant_id=? AND name=?",
            (rs, n) -> rs.getObject("id", UUID.class), tenantId, name);
        if (!existing.isEmpty()) {
            UUID serverId = existing.get(0);
            jdbc.update("UPDATE mcp_servers SET endpoint_url=?,auth_env=? WHERE id=?",
                request.mcpServerUrl(), request.authSecretRef() == null ? "" : request.authSecretRef(), serverId);
            return serverId;
        }
        UUID serverId = UUID.randomUUID();
        jdbc.update(
            "INSERT INTO mcp_servers(id,tenant_id,name,endpoint_url,auth_env,protocol_version) "
            + "VALUES(?,?,?,?,?,'2025-11-25')",
            serverId, tenantId, name, request.mcpServerUrl(),
            request.authSecretRef() == null ? "" : request.authSecretRef());
        return serverId;
    }

    private ToolView mapTool(ResultSet rs) throws SQLException {
        JsonNode schema;
        try {
            schema = mapper.readTree(rs.getString("input_schema_json"));
        } catch (Exception error) {
            schema = mapper.createObjectNode();
        }
        Instant createdAt = rs.getTimestamp("created_at") == null ? null : rs.getTimestamp("created_at").toInstant();
        return new ToolView(
            rs.getObject("id", UUID.class), rs.getObject("tenant_id", UUID.class), rs.getString("name"),
            rs.getString("version"), rs.getString("description"), schema, rs.getString("transport"),
            rs.getObject("server_id", UUID.class), rs.getString("remote_name"),
            rs.getString("execution_mode"), rs.getString("risk_level"), rs.getBoolean("enabled"),
            rs.getInt("timeout_ms"), createdAt);
    }

    private void audit(UUID tenantId, UUID userId, String action, UUID resourceId, String details) {
        jdbc.update(
            "INSERT INTO audit_logs(id,tenant_id,actor_user_id,action,resource_type,resource_id,details) "
            + "VALUES(gen_random_uuid(),?,?,?,'tool_definition',?,?)",
            tenantId, userId, action, resourceId, details);
    }
}
