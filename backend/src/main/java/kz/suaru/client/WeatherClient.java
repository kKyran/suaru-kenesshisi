package kz.suaru.client;

import java.io.IOException;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.time.Duration;
import java.time.Instant;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.TreeMap;
import java.util.concurrent.ConcurrentHashMap;
import kz.suaru.config.AppProperties;
import kz.suaru.engine.WeatherDay;
import kz.suaru.engine.WeatherSource;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;
import tools.jackson.databind.node.ArrayNode;
import tools.jackson.databind.node.ObjectNode;

/**
 * Open-Meteo: reanalysis for settled days, forecast model for recent and future days.
 *
 * <p>Settled reanalysis days never change, so they are kept on disk per location and only missing days
 * are requested. Forecasts are kept in memory for a short time.
 */
@Component
public class WeatherClient implements WeatherSource {

    private static final Logger log = LoggerFactory.getLogger(WeatherClient.class);
    private static final String ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive";
    private static final String FORECAST_URL = "https://api.open-meteo.com/v1/forecast";
    private static final int ARCHIVE_SAFE_LAG_DAYS = 7;
    private static final Duration FORECAST_TTL = Duration.ofHours(1);
    private static final String DAILY = "temperature_2m_max,temperature_2m_min,precipitation_sum,"
            + "et0_fao_evapotranspiration,wind_speed_10m_mean,relative_humidity_2m_min";

    private record CachedForecast(Instant fetchedAt, List<WeatherDay> days) {
    }

    private final HttpClient http = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(15)).build();
    private final JsonMapper mapper;
    private final Path cacheDir;
    private final Map<String, CachedForecast> forecasts = new ConcurrentHashMap<>();
    private final Map<String, Object> locationLocks = new ConcurrentHashMap<>();

    private final String archiveUrl;
    private final String forecastUrl;

    @Autowired
    public WeatherClient(JsonMapper mapper, AppProperties properties) {
        this(mapper, Path.of(properties.dataDir()).toAbsolutePath().normalize().resolve("weather_cache"),
                ARCHIVE_URL, FORECAST_URL);
    }

    WeatherClient(JsonMapper mapper, Path cacheDir, String archiveUrl, String forecastUrl) {
        this.mapper = mapper;
        this.cacheDir = cacheDir;
        this.archiveUrl = archiveUrl;
        this.forecastUrl = forecastUrl;
    }

    @Override
    public List<WeatherDay> load(double lat, double lon, LocalDate start, LocalDate stop, LocalDate today) {
        LocalDate archiveEnd = today.minusDays(ARCHIVE_SAFE_LAG_DAYS);
        List<WeatherDay> days = new ArrayList<>();
        if (!start.isAfter(archiveEnd)) {
            days.addAll(archive(lat, lon, start, stop.isBefore(archiveEnd) ? stop : archiveEnd));
        }
        if (stop.isAfter(archiveEnd)) {
            LocalDate forecastStart = start.isAfter(archiveEnd) ? start : archiveEnd.plusDays(1);
            days.addAll(forecast(lat, lon, forecastStart, stop));
        }
        LocalDate expected = start;
        for (WeatherDay day : days) {
            if (!day.date().equals(expected)) {
                throw new IllegalStateException("Weather series is not continuous at " + expected);
            }
            expected = expected.plusDays(1);
        }
        if (!expected.equals(stop.plusDays(1))) {
            throw new IllegalStateException("Weather series ended before " + stop);
        }
        return days;
    }

    private List<WeatherDay> archive(double lat, double lon, LocalDate start, LocalDate end) {
        String key = locationKey(lat, lon);
        synchronized (locationLocks.computeIfAbsent(key, k -> new Object())) {
            Path file = cacheDir.resolve(key + ".json");
            TreeMap<LocalDate, WeatherDay> cached = readCache(file);
            LocalDate firstMissing = null;
            LocalDate lastMissing = null;
            for (LocalDate day = start; !day.isAfter(end); day = day.plusDays(1)) {
                if (!cached.containsKey(day)) {
                    firstMissing = firstMissing == null ? day : firstMissing;
                    lastMissing = day;
                }
            }
            if (firstMissing != null) {
                for (WeatherDay day : fetch(archiveUrl, lat, lon, firstMissing, lastMissing)) {
                    cached.put(day.date(), day);
                }
                writeCache(file, cached);
            }
            return new ArrayList<>(cached.subMap(start, true, end, true).values());
        }
    }

    private List<WeatherDay> forecast(double lat, double lon, LocalDate start, LocalDate end) {
        String key = locationKey(lat, lon) + "_" + start + "_" + end;
        Instant now = Instant.now();
        forecasts.values().removeIf(entry -> entry.fetchedAt().plus(FORECAST_TTL).isBefore(now));
        CachedForecast hit = forecasts.get(key);
        if (hit != null) {
            return hit.days();
        }
        List<WeatherDay> days = List.copyOf(fetch(forecastUrl, lat, lon, start, end));
        forecasts.put(key, new CachedForecast(now, days));
        return days;
    }

    /** About one metre of precision; far finer than the weather grid. */
    private static String locationKey(double lat, double lon) {
        return String.format(Locale.ROOT, "%.5f_%.5f", lat, lon);
    }

    private TreeMap<LocalDate, WeatherDay> readCache(Path file) {
        TreeMap<LocalDate, WeatherDay> days = new TreeMap<>();
        if (!Files.exists(file)) {
            return days;
        }
        try {
            JsonNode root = mapper.readTree(Files.readString(file));
            root.properties().forEach(entry -> {
                JsonNode v = entry.getValue();
                LocalDate date = LocalDate.parse(entry.getKey());
                days.put(date, new WeatherDay(date, v.get(0).asDouble(), v.get(1).asDouble(),
                        v.get(2).asDouble(), v.get(3).asDouble()));
            });
        } catch (IOException | RuntimeException e) {
            log.warn("Ignoring unreadable weather cache {}", file, e);
            days.clear();
        }
        return days;
    }

    private void writeCache(Path file, TreeMap<LocalDate, WeatherDay> days) {
        ObjectNode root = mapper.createObjectNode();
        days.forEach((date, day) -> {
            ArrayNode values = root.putArray(date.toString());
            values.add(day.precipMm()).add(day.et0Mm()).add(day.wind10Ms()).add(day.rhMin());
        });
        try {
            Files.createDirectories(cacheDir);
            Path tmp = file.resolveSibling(file.getFileName() + ".tmp");
            Files.writeString(tmp, mapper.writeValueAsString(root));
            Files.move(tmp, file, StandardCopyOption.REPLACE_EXISTING, StandardCopyOption.ATOMIC_MOVE);
        } catch (IOException e) {
            log.warn("Could not write weather cache {}", file, e);
        }
    }

    private List<WeatherDay> fetch(String baseUrl, double lat, double lon, LocalDate start, LocalDate end) {
        String url = baseUrl + "?latitude=" + lat + "&longitude=" + lon
                + "&start_date=" + start + "&end_date=" + end
                + "&daily=" + URLEncoder.encode(DAILY, StandardCharsets.UTF_8)
                + "&wind_speed_unit=ms&timezone=" + URLEncoder.encode("Asia/Almaty", StandardCharsets.UTF_8);
        HttpRequest request = HttpRequest.newBuilder(URI.create(url)).timeout(Duration.ofSeconds(60)).GET().build();
        try {
            HttpResponse<String> response = http.send(request, HttpResponse.BodyHandlers.ofString());
            if (response.statusCode() != 200) {
                throw new IllegalStateException("Open-Meteo returned HTTP " + response.statusCode());
            }
            JsonNode daily = mapper.readTree(response.body()).path("daily");
            JsonNode times = daily.path("time");
            List<WeatherDay> days = new ArrayList<>(times.size());
            for (int i = 0; i < times.size(); i++) {
                days.add(new WeatherDay(LocalDate.parse(times.get(i).asString()),
                        required(daily, "precipitation_sum", i),
                        required(daily, "et0_fao_evapotranspiration", i),
                        required(daily, "wind_speed_10m_mean", i),
                        required(daily, "relative_humidity_2m_min", i)));
            }
            return days;
        } catch (IOException e) {
            throw new IllegalStateException("Open-Meteo request failed", e);
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException("Open-Meteo request interrupted", e);
        }
    }

    private static double required(JsonNode daily, String field, int index) {
        JsonNode value = daily.path(field).path(index);
        if (!value.isNumber()) {
            throw new IllegalStateException("Weather data has a gap in " + field);
        }
        return value.asDouble();
    }
}
