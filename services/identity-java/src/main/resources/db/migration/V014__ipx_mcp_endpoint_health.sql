-- WP11.6: endpoint health, circuit breaker state and protocol discovery.
--
-- The Gateway probes every registered endpoint with initialize + tools/list.
-- The result is persisted here so the registry API can report health without
-- a live probe, and so the circuit breaker survives a service restart.
ALTER TABLE mcp_servers
 ADD COLUMN endpoint_health_status VARCHAR(24) NOT NULL DEFAULT 'UNKNOWN',
 ADD COLUMN endpoint_last_checked_at TIMESTAMPTZ,
 ADD COLUMN endpoint_last_error VARCHAR(1000) NOT NULL DEFAULT '',
 ADD COLUMN endpoint_consecutive_failures INTEGER NOT NULL DEFAULT 0,
 ADD COLUMN endpoint_circuit_open_until TIMESTAMPTZ,
 ADD COLUMN endpoint_protocol_version VARCHAR(32) NOT NULL DEFAULT '',
 ADD COLUMN endpoint_discovered_tools JSONB NOT NULL DEFAULT '[]'::jsonb;

CREATE INDEX idx_mcp_servers_health ON mcp_servers(tenant_id,endpoint_health_status);

COMMENT ON COLUMN mcp_servers.endpoint_health_status IS 'UNKNOWN | HEALTHY | UNHEALTHY | CIRCUIT_OPEN';
COMMENT ON COLUMN mcp_servers.endpoint_circuit_open_until IS 'Calls are refused until this instant; set after 3 consecutive probe failures';
COMMENT ON COLUMN mcp_servers.endpoint_discovered_tools IS 'Tool list reported by the last successful tools/list probe';
COMMENT ON COLUMN mcp_servers.auth_env IS 'Name of the environment variable holding the credential; the secret value is never stored';
