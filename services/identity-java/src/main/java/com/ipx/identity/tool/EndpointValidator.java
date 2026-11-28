package com.ipx.identity.tool;

import com.fasterxml.jackson.databind.JsonNode;
import java.net.URI;
import java.net.URISyntaxException;
import java.util.Arrays;
import java.util.LinkedHashSet;
import java.util.Locale;
import java.util.Set;

/**
 * Validation of remote MCP endpoints and tool JSON Schemas.
 *
 * <p>Kept free of Spring and JDBC so it can be unit tested directly and
 * reused by the registry service and any future probe.
 */
public final class EndpointValidator {
    private EndpointValidator() {}

    /** Raised when an endpoint or schema violates the platform rules. */
    public static class ValidationException extends RuntimeException {
        public ValidationException(String message) { super(message); }
    }

    /**
     * Validates an endpoint URL.
     *
     * <p>The URL must be absolute HTTP(S) and, when an allowlist is
     * configured, its host must appear on it. This is what stops a tenant
     * from pointing the gateway at an internal address of its choosing.
     *
     * @param url endpoint URL
     * @param allowedHosts comma separated host allowlist, may be empty
     */
    public static URI validateEndpointUrl(String url, String allowedHosts) {
        if (url == null || url.isBlank()) {
            throw new ValidationException("MCP endpoint URL is required");
        }
        URI uri;
        try {
            uri = new URI(url.trim());
        } catch (URISyntaxException error) {
            throw new ValidationException("MCP endpoint URL is malformed");
        }
        String scheme = uri.getScheme() == null ? "" : uri.getScheme().toLowerCase(Locale.ROOT);
        if (!scheme.equals("http") && !scheme.equals("https")) {
            throw new ValidationException("MCP endpoint must use http or https");
        }
        if (uri.getHost() == null || uri.getHost().isBlank()) {
            throw new ValidationException("MCP endpoint must contain a host");
        }
        Set<String> hosts = parseHosts(allowedHosts);
        if (!hosts.isEmpty() && !hosts.contains(uri.getHost().toLowerCase(Locale.ROOT))) {
            throw new ValidationException("MCP endpoint host is not allowed: " + uri.getHost());
        }
        return uri;
    }

    /** Parses a comma separated host allowlist. */
    public static Set<String> parseHosts(String allowedHosts) {
        Set<String> hosts = new LinkedHashSet<>();
        if (allowedHosts == null || allowedHosts.isBlank()) {
            return hosts;
        }
        Arrays.stream(allowedHosts.split(","))
            .map(String::trim)
            .filter(host -> !host.isEmpty())
            .map(host -> host.toLowerCase(Locale.ROOT))
            .forEach(hosts::add);
        return hosts;
    }

    /**
     * Validates a tool JSON Schema.
     *
     * <p>The protocol requires an object schema with an explicit
     * {@code additionalProperties:false} so a remote server cannot receive
     * arguments the platform never validated.
     */
    public static void validateInputSchema(JsonNode schema) {
        if (schema == null || !schema.isObject()) {
            throw new ValidationException("inputSchema must be a JSON object");
        }
        if (!"object".equals(schema.path("type").asText())) {
            throw new ValidationException("inputSchema type must be object");
        }
        if (!schema.has("properties")) {
            throw new ValidationException("inputSchema must declare properties");
        }
        if (!schema.path("additionalProperties").isBoolean()
            || schema.path("additionalProperties").asBoolean()) {
            throw new ValidationException("inputSchema must set additionalProperties to false");
        }
        JsonNode required = schema.path("required");
        if (!required.isArray()) {
            throw new ValidationException("inputSchema must declare a required array");
        }
        JsonNode properties = schema.get("properties");
        for (JsonNode name : required) {
            if (!name.isTextual() || !properties.has(name.asText())) {
                throw new ValidationException("required property is not declared in properties");
            }
        }
    }

    /** Derives a stable endpoint name from a URL when the caller did not supply one. */
    public static String deriveServerName(String url) {
        URI uri = URI.create(url.trim());
        String host = uri.getHost() == null ? "mcp" : uri.getHost().toLowerCase(Locale.ROOT);
        return host.replaceAll("[^a-z0-9_-]+", "-");
    }
}
