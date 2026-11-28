package com.ipx.mcp.reference;

import com.fasterxml.jackson.databind.node.ObjectNode;
import java.util.List;
import java.util.Map;
import org.springframework.stereotype.Component;

/**
 * The tool catalogue of the reference server.
 *
 * <p>An enterprise service replaces this class with its own business tools; the
 * protocol contract stays the same, which is what makes the tool registrable
 * from any language.
 */
@Component
public class ToolCatalog {

  public static final String TOOL_NAME = "crm_customer_lookup";
  /**
   * The second tool of the reference chain: it consumes the output of the first
   * one, which is what the orchestrator dependency handling is verified against.
   */
  public static final String REPORT_TOOL_NAME = "crm_customer_report";

  private static final Map<String, Map<String, String>> CUSTOMERS =
      Map.of(
          "C-10086", Map.of("customer_id", "C-10086", "name", "张三", "level", "VIP"),
          "C-10087", Map.of("customer_id", "C-10087", "name", "李四", "level", "NORMAL"));

  /** JSON Schema of the reference tool. */
  public ObjectNode inputSchema() {
    ObjectNode schema = com.fasterxml.jackson.databind.node.JsonNodeFactory.instance.objectNode();
    schema.put("type", "object");
    ObjectNode properties = schema.putObject("properties");
    properties.putObject("customer_id").put("type", "string");
    schema.putArray("required").add("customer_id");
    schema.put("additionalProperties", false);
    return schema;
  }

  /** JSON Schema of the report tool, which consumes the lookup output. */
  public ObjectNode reportSchema() {
    ObjectNode schema = com.fasterxml.jackson.databind.node.JsonNodeFactory.instance.objectNode();
    schema.put("type", "object");
    ObjectNode properties = schema.putObject("properties");
    properties.putObject("customer_id").put("type", "string");
    properties.putObject("level").put("type", "string");
    schema.putArray("required").add("customer_id").add("level");
    schema.put("additionalProperties", false);
    return schema;
  }

  /** Result of a successful lookup. */
  public record Lookup(Map<String, String> customer) {}

  /** Raised when the caller arguments do not satisfy the tool schema. */
  public static class InvalidArgumentsException extends RuntimeException {
    public InvalidArgumentsException(String message) {
      super(message);
    }
  }

  /**
   * Validates the arguments against the tool schema and returns the customer.
   *
   * @throws InvalidArgumentsException when the arguments do not satisfy the schema
   */
  public Lookup lookup(Map<String, Object> arguments) {
    if (arguments == null) {
      throw new InvalidArgumentsException("arguments must be an object");
    }
    if (!arguments.containsKey("customer_id")) {
      throw new InvalidArgumentsException("missing required argument: customer_id");
    }
    for (String key : arguments.keySet()) {
      if (!"customer_id".equals(key)) {
        throw new InvalidArgumentsException("unexpected argument: " + key);
      }
    }
    Object raw = arguments.get("customer_id");
    if (!(raw instanceof String customerId)) {
      throw new InvalidArgumentsException("argument customer_id must be a string");
    }
    String trimmed = customerId.trim();
    if (trimmed.isEmpty()) {
      throw new InvalidArgumentsException("customer_id must not be blank");
    }
    return new Lookup(
        CUSTOMERS.getOrDefault(
            trimmed, Map.of("customer_id", trimmed, "name", "未知客户", "level", "UNKNOWN")));
  }

  /**
   * Builds an analysis report from a customer record.
   *
   * @throws InvalidArgumentsException when the arguments do not satisfy the schema
   */
  public Map<String, String> buildReport(Map<String, Object> arguments) {
    if (arguments == null) {
      throw new InvalidArgumentsException("arguments must be an object");
    }
    for (String required : List.of("customer_id", "level")) {
      if (!arguments.containsKey(required)) {
        throw new InvalidArgumentsException("missing required argument: " + required);
      }
    }
    for (String key : arguments.keySet()) {
      if (!"customer_id".equals(key) && !"level".equals(key)) {
        throw new InvalidArgumentsException("unexpected argument: " + key);
      }
    }
    Object rawLevel = arguments.get("level");
    if (!(rawLevel instanceof String level)) {
      throw new InvalidArgumentsException("argument level must be a string");
    }
    if (!List.of("VIP", "NORMAL", "UNKNOWN").contains(level)) {
      throw new InvalidArgumentsException("level must be VIP, NORMAL or UNKNOWN");
    }
    Object rawCustomer = arguments.get("customer_id");
    if (!(rawCustomer instanceof String customerId)) {
      throw new InvalidArgumentsException("argument customer_id must be a string");
    }
    return Map.of(
        "customer_id", customerId,
        "level", level,
        "report", "客户 " + customerId + " 等级 " + level + "，经营分析报告已生成");
  }

  /** Human readable summary of a customer record. */
  public String summarize(Map<String, String> customer) {
    return "客户 %s 姓名 %s 等级 %s"
        .formatted(customer.get("customer_id"), customer.get("name"), customer.get("level"));
  }
}
