# IPX MCP reference server — Java (Spring Boot)
FROM maven:3.9-eclipse-temurin-17 AS build
WORKDIR /src
COPY pom.xml ./
COPY src ./src
RUN mvn -B package -DskipTests

FROM eclipse-temurin:17-jre
RUN apt-get update && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY --from=build /src/target/ipx-mcp-reference-java.jar ./server.jar
ENV IPX_MCP_PORT=8201 IPX_MCP_AUTH_MODE=bearer JAVA_OPTS="-XX:+UseSerialGC"
EXPOSE 8201
ENTRYPOINT ["sh", "-c", "java $JAVA_OPTS -jar /app/server.jar --server.port=$IPX_MCP_PORT"]
