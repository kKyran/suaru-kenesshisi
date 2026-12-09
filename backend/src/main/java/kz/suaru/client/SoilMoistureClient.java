package kz.suaru.client;

import java.io.IOException;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.time.Duration;
import java.time.LocalDate;
import java.util.LinkedHashMap;
import java.util.Map;
import kz.suaru.config.AppProperties;
import kz.suaru.engine.SoilMoistureSource;
import org.springframework.stereotype.Component;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

/** Calls the soil-moisture ML endpoint of the internal Python service. */
@Component
public class SoilMoistureClient implements SoilMoistureSource {

    private final HttpClient http = HttpClient.newBuilder()
            .version(HttpClient.Version.HTTP_1_1)
            .connectTimeout(Duration.ofSeconds(5))
            .build();
    private final JsonMapper mapper;
    private final URI endpoint;

    public SoilMoistureClient(JsonMapper mapper, AppProperties properties) {
        this.mapper = mapper;
        this.endpoint = URI.create(properties.ndviServiceUrl().replaceAll("/+$", "") + "/soil-moisture");
    }

    @Override
    public JsonNode forecast(double lat, double lon, LocalDate asOf, LocalDate today) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("lat", lat);
        body.put("lon", lon);
        body.put("as_of", asOf.toString());
        body.put("today", today.toString());
        HttpRequest request = HttpRequest.newBuilder(endpoint)
                .timeout(Duration.ofMinutes(2))
                .header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString(mapper.writeValueAsString(body)))
                .build();
        try {
            HttpResponse<String> response = http.send(request, HttpResponse.BodyHandlers.ofString());
            if (response.statusCode() != 200) {
                throw new IllegalStateException("Soil-moisture service returned HTTP " + response.statusCode());
            }
            return mapper.readTree(response.body());
        } catch (IOException e) {
            throw new IllegalStateException("Soil-moisture request failed", e);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException("Soil-moisture request interrupted", e);
        }
    }
}
