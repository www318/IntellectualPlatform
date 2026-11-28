package com.ipx.mcp.reference;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;

/**
 * Entry point of the IPX MCP reference server (Java / Spring Boot).
 *
 * <p>Start it with the shared internal HMAC secret:
 *
 * <pre>
 *   IPX_INTERNAL_HMAC_SECRET=dev-secret java -jar target/ipx-mcp-reference-java.jar --server.port=8205
 * </pre>
 */
@SpringBootApplication
public class McpReferenceApplication {

  public static void main(String[] args) {
    SpringApplication.run(McpReferenceApplication.class, args);
  }
}
