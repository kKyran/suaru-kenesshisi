package kz.suaru.service;

import jakarta.annotation.PreDestroy;
import java.time.LocalDate;
import java.time.OffsetDateTime;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import kz.suaru.client.NdviClient;
import kz.suaru.engine.AnalysisEngine;
import kz.suaru.engine.AnalysisParams;
import kz.suaru.engine.Catalog;
import kz.suaru.engine.Crop;
import kz.suaru.engine.IrrigationEvent;
import kz.suaru.engine.NdviSource;
import kz.suaru.engine.SoilMoistureSource;
import kz.suaru.engine.WeatherSource;
import kz.suaru.security.CurrentUser;
import kz.suaru.web.AnalysisRequest;
import kz.suaru.web.ApiException;
import net.sf.geographiclib.Geodesic;
import net.sf.geographiclib.PolygonArea;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;
import tools.jackson.databind.node.ArrayNode;
import tools.jackson.databind.node.ObjectNode;

@Service
public class AnalysisService {

    private static final Logger log = LoggerFactory.getLogger(AnalysisService.class);
    /** Open-Meteo days are requested in this zone, so "today" must match it. */
    public static final ZoneId FARM_ZONE = ZoneId.of("Asia/Almaty");
    private static final double MIN_AREA_HA = 0.5;
    private static final double MAX_AREA_HA = 1000.0;
    private static final int MAX_RUNNING_JOBS = 2;
    private static final int MAX_CUTS = 6;
    private static final int MAX_LOG_ENTRIES = 60;
    private static final DateTimeFormatter DISPLAY_DATE = DateTimeFormatter.ofPattern("dd.MM.yyyy");

    private final JdbcTemplate jdbc;
    private final TransactionTemplate transactions;
    private final JsonMapper mapper;
    private final WeatherSource weather;
    private final NdviSource ndvi;
    private final SoilMoistureSource soilMoisture;
    private final ExecutorService executor = Executors.newFixedThreadPool(2);

    public AnalysisService(JdbcTemplate jdbc, TransactionTemplate transactions, JsonMapper mapper,
                           WeatherSource weather, NdviSource ndvi, SoilMoistureSource soilMoisture) {
        this.jdbc = jdbc;
        this.transactions = transactions;
        this.mapper = mapper;
        this.weather = weather;
        this.ndvi = ndvi;
        this.soilMoisture = soilMoisture;
    }

    @PreDestroy
    void shutdown() {
        executor.shutdownNow();
    }

    private record ValidGeometry(JsonNode geometry, double areaHa, double lon, double lat) {
    }

    public String create(AnalysisRequest request, CurrentUser user) {
        String name = request.name() == null ? "" : request.name().strip();
        if (name.isEmpty() || name.length() > 80) {
            throw new ApiException(422, "Егістік атауын енгізіңіз (80 таңбаға дейін).");
        }
        if (request.crop() == null || !Catalog.CROPS.containsKey(request.crop())
                || request.soil() == null || !Catalog.SOILS.containsKey(request.soil())
                || request.method() == null || !Catalog.EFFICIENCY.containsKey(request.method())
                || request.sowing() == null) {
            throw new ApiException(422, "Дақыл, топырақ, суару тәсілі және егу күнін тексеріңіз.");
        }
        List<LocalDate> cuts = request.cuts() == null ? List.of() : request.cuts().stream().sorted().toList();
        List<IrrigationEvent> irrigationLog = irrigationLog(request);
        if (cuts.size() > MAX_CUTS) {
            throw new ApiException(422, "Ору күндері тым көп.");
        }
        ValidGeometry geometry = validGeometry(request.geometry());
        validateSeason(request, Catalog.CROPS.get(request.crop()), cuts, irrigationLog);

        AnalysisParams params = new AnalysisParams(geometry.geometry(), geometry.areaHa(), geometry.lat(),
                geometry.lon(), request.crop(), request.sowing(), request.soil(), request.method(), cuts,
                request.asOf(), irrigationLog);
        String id = UUID.randomUUID().toString().replace("-", "");
        transactions.executeWithoutResult(status -> {
            Integer running = jdbc.queryForObject(
                    "SELECT COUNT(*) FROM analyses WHERE user_id = ? AND status = 'running'",
                    Integer.class, user.id());
            if (running != null && running >= MAX_RUNNING_JOBS) {
                throw new ApiException(429, "Алдыңғы есептеулер аяқталғанын күтіңіз.");
            }
            jdbc.update("INSERT INTO analyses (id, user_id, name, created_at, status, params) "
                            + "VALUES (?, ?, ?, ?, 'running', ?)",
                    id, user.id(), name, OffsetDateTime.now(ZoneOffset.UTC).toString(),
                    mapper.writeValueAsString(params.toMap()));
        });
        executor.submit(() -> run(id, params));
        return id;
    }

    public List<Map<String, Object>> list(CurrentUser user) {
        return jdbc.query("""
                SELECT id, name, status, params FROM analyses WHERE user_id = ?
                ORDER BY created_at DESC LIMIT 30""",
                (row, index) -> {
                    JsonNode params = mapper.readTree(row.getString("params"));
                    Map<String, Object> item = new LinkedHashMap<>();
                    item.put("id", row.getString("id"));
                    item.put("name", row.getString("name"));
                    item.put("status", row.getString("status"));
                    item.put("crop", params.path("crop").asString());
                    item.put("sowing", params.path("sowing").asString());
                    item.put("area_ha", Math.round(params.path("area_ha").asDouble() * 100) / 100.0);
                    return item;
                },
                user.id());
    }

    public Map<String, Object> get(String id, CurrentUser user) {
        List<Map<String, Object>> rows = jdbc.query(
                "SELECT id, name, status, error, params, result FROM analyses WHERE id = ? AND user_id = ?",
                (row, index) -> {
                    String result = row.getString("result");
                    Map<String, Object> item = new LinkedHashMap<>();
                    item.put("id", row.getString("id"));
                    item.put("name", row.getString("name"));
                    item.put("status", row.getString("status"));
                    item.put("error", row.getString("error"));
                    item.put("params", mapper.readTree(row.getString("params")));
                    item.put("result", result == null ? null : mapper.readTree(result));
                    return item;
                },
                id, user.id());
        if (rows.isEmpty()) {
            throw new ApiException(404, "Талдау табылмады.");
        }
        return rows.get(0);
    }

    private void run(String id, AnalysisParams params) {
        try {
            LocalDate today = LocalDate.now(FARM_ZONE);
            Map<String, Object> result = AnalysisEngine.compute(params, weather, ndvi, today);
            result.put("soil_moisture", soilMoistureForecast(params, today));
            jdbc.update("UPDATE analyses SET status = 'done', result = ? WHERE id = ?",
                    mapper.writeValueAsString(result), id);
        } catch (Exception e) {
            log.error("Analysis {} failed", id, e);
            String message = e instanceof NdviClient.ServiceUnavailableException
                    ? "Спутник сервисі қосылмаған. NDVI сервисін іске қосып, қайталаңыз."
                    : "Деректерді алу немесе есептеу сәтсіз аяқталды. Біраздан кейін қайталаңыз.";
            jdbc.update("UPDATE analyses SET status = 'failed', error = ? WHERE id = ?", message, id);
        }
    }

    /** The ML forecast is supplementary: when it fails, the analysis still completes without it. */
    private Object soilMoistureForecast(AnalysisParams params, LocalDate today) {
        LocalDate asOf = params.asOf() == null ? today : params.asOf();
        try {
            return soilMoisture.forecast(params.lat(), params.lon(), asOf, today);
        } catch (RuntimeException e) {
            log.warn("Soil-moisture forecast failed: {}", e.getMessage());
            return Map.of("status", "unavailable");
        }
    }

    private static List<IrrigationEvent> irrigationLog(AnalysisRequest request) {
        if (request.irrigationLog() == null) {
            return List.of();
        }
        if (request.irrigationLog().size() > MAX_LOG_ENTRIES) {
            throw new ApiException(422, "Нақты суару жазбалары тым көп.");
        }
        List<IrrigationEvent> events = new ArrayList<>();
        for (AnalysisRequest.Irrigation entry : request.irrigationLog()) {
            Double gross = entry.grossM3Ha();
            if (entry.date() == null || (gross != null && !(gross > 0 && gross <= 5000))) {
                throw new ApiException(422, "Нақты суару мөлшері 0–5000 м³/га болуы керек.");
            }
            events.add(new IrrigationEvent(entry.date(), gross));
        }
        events.sort((a, b) -> a.date().compareTo(b.date()));
        return events;
    }

    private ValidGeometry validGeometry(JsonNode geometry) {
        if (geometry == null || !"Polygon".equals(geometry.path("type").asString(""))
                || !geometry.path("coordinates").isArray() || geometry.path("coordinates").size() != 1) {
            throw new ApiException(422, "Егістік бір тұтас полигон болуы керек.");
        }
        List<double[]> ring = new ArrayList<>();
        for (JsonNode point : geometry.path("coordinates").get(0)) {
            if (!point.path(0).isNumber() || !point.path(1).isNumber()) {
                throw new ApiException(422, "Полигон координаталары қате.");
            }
            ring.add(new double[] {point.get(0).asDouble(), point.get(1).asDouble()});
        }
        if (!ring.isEmpty() && !java.util.Arrays.equals(ring.get(0), ring.get(ring.size() - 1))) {
            ring.add(ring.get(0).clone());
        }
        if (ring.size() < 4) {
            throw new ApiException(422, "Полигонда кемінде 3 нүкте болуы керек.");
        }
        for (double[] p : ring) {
            if (p[0] < 46 || p[0] > 88 || p[1] < 40 || p[1] > 56) {
                throw new ApiException(422, "Егістік Қазақстан аумағында болуы керек.");
            }
        }
        PolygonArea polygon = new PolygonArea(Geodesic.WGS84, false);
        double lonSum = 0;
        double latSum = 0;
        int vertices = ring.size() - 1;
        for (int i = 0; i < vertices; i++) {
            polygon.AddPoint(ring.get(i)[1], ring.get(i)[0]);
            lonSum += ring.get(i)[0];
            latSum += ring.get(i)[1];
        }
        double areaHa = Math.abs(polygon.Compute().area) / 10_000;
        if (areaHa < MIN_AREA_HA || areaHa > MAX_AREA_HA) {
            throw new ApiException(422, "Егістік ауданы 0.5–1000 га болуы керек.");
        }
        ObjectNode clean = mapper.createObjectNode();
        clean.put("type", "Polygon");
        ArrayNode rings = clean.putArray("coordinates");
        ArrayNode outer = rings.addArray();
        ring.forEach(p -> outer.addArray().add(p[0]).add(p[1]));
        return new ValidGeometry(clean, areaHa, lonSum / vertices, latSum / vertices);
    }

    private static void validateSeason(AnalysisRequest request, Crop crop, List<LocalDate> cuts,
                                       List<IrrigationEvent> irrigationLog) {
        LocalDate today = LocalDate.now(FARM_ZONE);
        LocalDate sowing = request.sowing();
        LocalDate asOf = request.asOf() == null ? today : request.asOf();
        if (sowing.getYear() < 2019) {
            throw new ApiException(422, "Егу күні 2019 жылдан кейін болуы керек.");
        }
        if (!sowing.isBefore(today)) {
            throw new ApiException(422, "Егу күні бүгіннен бұрын болуы керек.");
        }
        if (asOf.isBefore(sowing) || asOf.isAfter(today)) {
            throw new ApiException(422, "Кеңес күні егу күні мен бүгін аралығында болуы керек.");
        }
        HashSet<LocalDate> logged = new HashSet<>();
        for (IrrigationEvent event : irrigationLog) {
            if (!logged.add(event.date())) {
                throw new ApiException(422, "Бір күн үшін бір ғана суару енгізіңіз.");
            }
            if (event.date().isBefore(sowing) || event.date().isAfter(asOf)) {
                throw new ApiException(422, "Нақты суару күндері егу күні мен кеңес күні аралығында болуы керек.");
            }
        }
        if (!cuts.isEmpty() && !"alfalfa".equals(request.crop())) {
            throw new ApiException(422, "Ору күндері тек жоңышқаға енгізіледі.");
        }
        long previous = 60;
        int lateStart = crop.lateStart();
        for (LocalDate cut : cuts) {
            long day = java.time.temporal.ChronoUnit.DAYS.between(sowing, cut);
            if (!(previous < day && day < lateStart - 1)) {
                throw new ApiException(422, "Ору күндері егуден кемінде 61 күн кейін, өзара кемінде 31 күн аралықпен және "
                        + sowing.plusDays(lateStart - 2L).format(DISPLAY_DATE) + " дейін болуы керек.");
            }
            previous = day + 30;
        }
    }
}
