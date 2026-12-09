package kz.suaru.client;

import static org.junit.jupiter.api.Assertions.assertEquals;

import com.sun.net.httpserver.HttpServer;
import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import kz.suaru.engine.WeatherDay;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import tools.jackson.databind.json.JsonMapper;

/** Settled days are read from disk; only missing days and stale forecasts go to Open-Meteo. */
class WeatherClientCacheTest {

    private static final Pattern RANGE = Pattern.compile("start_date=([0-9-]+)&end_date=([0-9-]+)");

    @TempDir
    Path cacheDir;

    private HttpServer server;
    private final List<String> archiveCalls = new ArrayList<>();
    private final List<String> forecastCalls = new ArrayList<>();
    private WeatherClient client;

    @BeforeEach
    void start() throws IOException {
        server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/archive", exchange -> respond(exchange, archiveCalls));
        server.createContext("/forecast", exchange -> respond(exchange, forecastCalls));
        server.start();
        String base = "http://127.0.0.1:" + server.getAddress().getPort();
        client = new WeatherClient(JsonMapper.builder().build(), cacheDir, base + "/archive", base + "/forecast");
    }

    @AfterEach
    void stop() {
        server.stop(0);
    }

    private static void respond(com.sun.net.httpserver.HttpExchange exchange, List<String> calls) throws IOException {
        Matcher m = RANGE.matcher(exchange.getRequestURI().getQuery());
        m.find();
        LocalDate from = LocalDate.parse(m.group(1));
        LocalDate to = LocalDate.parse(m.group(2));
        calls.add(from + ".." + to);
        StringBuilder time = new StringBuilder();
        StringBuilder values = new StringBuilder();
        for (LocalDate d = from; !d.isAfter(to); d = d.plusDays(1)) {
            time.append(time.isEmpty() ? "" : ",").append('"').append(d).append('"');
            values.append(values.isEmpty() ? "" : ",").append(d.getDayOfMonth());
        }
        String body = "{\"daily\":{\"time\":[" + time + "],\"precipitation_sum\":[" + values
                + "],\"et0_fao_evapotranspiration\":[" + values + "],\"wind_speed_10m_mean\":[" + values
                + "],\"relative_humidity_2m_min\":[" + values + "]}}";
        byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
        exchange.sendResponseHeaders(200, bytes.length);
        exchange.getResponseBody().write(bytes);
        exchange.close();
    }

    @Test
    void archiveIsFetchedOnlyForMissingDays() {
        LocalDate sowing = LocalDate.of(2026, 4, 1);
        List<WeatherDay> first = client.load(43.1, 68.2, sowing, LocalDate.of(2026, 6, 6), LocalDate.of(2026, 6, 1));
        assertEquals(67, first.size());
        assertEquals(List.of("2026-04-01..2026-05-25"), archiveCalls);
        assertEquals(List.of("2026-05-26..2026-06-06"), forecastCalls);

        // Same day again: archive from disk, forecast from memory.
        client.load(43.1, 68.2, sowing, LocalDate.of(2026, 6, 6), LocalDate.of(2026, 6, 1));
        assertEquals(1, archiveCalls.size());
        assertEquals(1, forecastCalls.size());

        // Ten days later only the newly settled days are requested.
        List<WeatherDay> later = client.load(43.1, 68.2, sowing, LocalDate.of(2026, 6, 16), LocalDate.of(2026, 6, 11));
        assertEquals(List.of("2026-04-01..2026-05-25", "2026-05-26..2026-06-04"), archiveCalls);
        assertEquals(77, later.size());
        assertEquals(LocalDate.of(2026, 6, 16), later.get(later.size() - 1).date());
    }

    @Test
    void diskCacheSurvivesANewClient() {
        LocalDate sowing = LocalDate.of(2025, 4, 1);
        LocalDate end = LocalDate.of(2025, 9, 30);
        List<WeatherDay> first = client.load(43.1, 68.2, sowing, end, LocalDate.of(2026, 6, 1));
        String base = "http://127.0.0.1:" + server.getAddress().getPort();
        WeatherClient restarted = new WeatherClient(JsonMapper.builder().build(), cacheDir,
                base + "/archive", base + "/forecast");
        List<WeatherDay> second = restarted.load(43.1, 68.2, sowing, end, LocalDate.of(2026, 6, 1));
        assertEquals(1, archiveCalls.size());
        assertEquals(first, second);
    }
}
