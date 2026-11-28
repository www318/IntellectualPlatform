package com.ipx.identity.tool;

import static org.junit.jupiter.api.Assertions.*;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import org.junit.jupiter.api.Test;

class EndpointValidatorTest {
    private final ObjectMapper mapper = new ObjectMapper();

    private ObjectNode schema(String additionalProperties, boolean withRequired) {
        ObjectNode schema = mapper.createObjectNode();
        schema.put("type", "object");
        schema.putObject("properties").putObject("customer_id").put("type", "string");
        if (withRequired) {
            schema.putArray("required").add("customer_id");
        }
        schema.put("additionalProperties", additionalProperties.equals("true"));
        return schema;
    }

    @Test void endpointMustBeAbsoluteHttpAndOnTheAllowlist() {
        assertDoesNotThrow(() -> EndpointValidator.validateEndpointUrl("https://crm-mcp.example.com/mcp", "crm-mcp.example.com"));
        assertThrows(EndpointValidator.ValidationException.class,
            () -> EndpointValidator.validateEndpointUrl("ftp://crm-mcp.example.com/mcp", ""));
        assertThrows(EndpointValidator.ValidationException.class,
            () -> EndpointValidator.validateEndpointUrl("/relative/mcp", ""));
        assertThrows(EndpointValidator.ValidationException.class,
            () -> EndpointValidator.validateEndpointUrl("https://evil.example.com/mcp", "crm-mcp.example.com"));
    }

    @Test void allowlistParsingIgnoresCaseAndBlanks() {
        assertEquals(java.util.Set.of("a.example.com", "b.example.com"),
            EndpointValidator.parseHosts(" A.example.com , ,b.example.com "));
        assertTrue(EndpointValidator.parseHosts("").isEmpty());
    }

    @Test void schemaMustBeAClosedObjectSchema() {
        assertDoesNotThrow(() -> EndpointValidator.validateInputSchema(schema("false", true)));
        assertThrows(EndpointValidator.ValidationException.class,
            () -> EndpointValidator.validateInputSchema(schema("true", true)));
        assertThrows(EndpointValidator.ValidationException.class,
            () -> EndpointValidator.validateInputSchema(schema("false", false)));
        ObjectNode notObject = mapper.createObjectNode();
        notObject.put("type", "string");
        assertThrows(EndpointValidator.ValidationException.class,
            () -> EndpointValidator.validateInputSchema(notObject));
    }

    @Test void requiredPropertiesMustExistInProperties() {
        ObjectNode schema = schema("false", true);
        schema.putArray("required").add("missing_field");
        assertThrows(EndpointValidator.ValidationException.class,
            () -> EndpointValidator.validateInputSchema(schema));
    }

    @Test void serverNameIsDerivedFromTheHost() {
        assertEquals("crm-mcp-example-com", EndpointValidator.deriveServerName("https://crm-mcp.example.com/mcp"));
    }
}
