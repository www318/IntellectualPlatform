FROM maven:3.9-eclipse-temurin-17 AS build
WORKDIR /src
COPY services/identity-java/pom.xml ./pom.xml
COPY services/identity-java/src ./src
RUN mvn -B -DskipTests package

FROM eclipse-temurin:17-jre
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/* \
    && useradd --system --uid 10001 ipx
WORKDIR /app
COPY --from=build /src/target/identity-service-0.1.0-SNAPSHOT.jar /app/identity.jar
USER ipx
EXPOSE 8081
ENTRYPOINT ["java", "-XX:MaxRAMPercentage=75", "-jar", "/app/identity.jar"]
