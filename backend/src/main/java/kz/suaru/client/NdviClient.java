package kz.suaru.client;

import java.io.IOException;
import java.net.ConnectException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpConnectTimeoutException;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import kz.suaru.config.AppProperties;
import kz.suaru.engine.NdviObservation;
import kz.suaru.engine.NdviSource;
import org.springframework.stereotype.Component;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

/** Calls the internal Python service that reads Sentinel-2 imagery. */
@Component
public class NdviClient implements NdviSource {

    public static class ServiceUnavailableException extends RuntimeException {
        public ServiceUnavailableException(Throwable cause) {
            super("NDVI service is not reachable", cause);
        }
    }

    private final HttpClient http = HttpClient.newBuilder()
            .version(HttpClient.Version.HTTP_1_1)
            .connectTimeout(Duration.ofSeconds(5))
            .build();
    private final JsonMapper mapper;
    private final URI endpoint;

    public NdviClient(JsonMapper mapper, AppProperties properties) {
        this.mapper = mapper;
        this.endpoint = URI.create(properties.ndviServiceUrl().replaceAll("/+$", "") + "/ndvi");
    }

    @Override
    public List<NdviObservation> fetch(JsonNode geometry, LocalDate start, LocalDate end) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("geometry", geometry);
        body.put("start", start.toString());
        body.put("end", end.toString());
        HttpRequest request = HttpRequest.newBuilder(endpoint)
                .timeout(Duration.ofMinutes(10))
                .header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString(mapper.writeValueAsString(body)))
                .build();
        try {
            HttpResponse<String> response = http.send(request, HttpResponse.BodyHandlers.ofString());
            if (response.statusCode() != 200) {
                throw new IllegalStateException("NDVI service returned HTTP " + response.statusCode());
            }
            JsonNode payload = mapper.readTree(response.body());
            if (payload.path("insufficient").asBoolean()) {
                return null;
            }
            List<NdviObservation> observations = new ArrayList<>();
            payload.path("observations").forEach(item -> observations.add(new NdviObservation(
                    LocalDate.parse(item.path("date").asString()), item.path("ndvi").asDouble())));
            return observations;
        } catch (ConnectException | HttpConnectTimeoutException e) {
            throw new ServiceUnavailableException(e);
        } catch (IOException e) {
            throw new IllegalStateException("NDVI request failed", e);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException("NDVI request interrupted", e);
        }
    }
}
