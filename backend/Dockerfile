FROM maven:3.9-eclipse-temurin-21 AS build
WORKDIR /src
COPY pom.xml .
RUN mvn -q dependency:go-offline
COPY src src
RUN mvn -q -DskipTests package

FROM eclipse-temurin:21-jre
WORKDIR /app
COPY --from=build /src/target/irrigation-backend-1.0.0.jar app.jar
ENV SERVER_ADDRESS=0.0.0.0 \
    APP_DATA_DIR=/data \
    NDVI_SERVICE_URL=http://ndvi:8001
EXPOSE 8000
ENTRYPOINT ["java", "-jar", "/app/app.jar"]
