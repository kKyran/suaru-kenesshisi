package kz.suaru.engine;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import tools.jackson.databind.JsonNode;

public record AnalysisParams(
        JsonNode geometry,
        double areaHa,
        double lat,
        double lon,
        String crop,
        LocalDate sowing,
        String soil,
        String method,
        List<LocalDate> cuts,
        LocalDate asOf,
        List<IrrigationEvent> irrigationLog) {

    public Map<String, Object> toMap() {
        List<Map<String, Object>> log = new ArrayList<>();
        for (IrrigationEvent event : irrigationLog) {
            Map<String, Object> entry = new LinkedHashMap<>();
            entry.put("date", event.date().toString());
            entry.put("gross_m3_ha", event.grossM3Ha());
            log.add(entry);
        }
        Map<String, Object> map = new LinkedHashMap<>();
        map.put("geometry", geometry);
        map.put("area_ha", areaHa);
        map.put("lat", lat);
        map.put("lon", lon);
        map.put("crop", crop);
        map.put("sowing", sowing.toString());
        map.put("soil", soil);
        map.put("method", method);
        map.put("cuts", cuts.stream().map(LocalDate::toString).toList());
        map.put("as_of", asOf == null ? null : asOf.toString());
        map.put("irrigation_log", log);
        return map;
    }

    public static AnalysisParams fromJson(JsonNode node) {
        List<LocalDate> cuts = new ArrayList<>();
        node.path("cuts").forEach(cut -> cuts.add(LocalDate.parse(cut.asString())));
        List<IrrigationEvent> log = new ArrayList<>();
        node.path("irrigation_log").forEach(entry -> {
            JsonNode gross = entry.path("gross_m3_ha");
            log.add(new IrrigationEvent(LocalDate.parse(entry.path("date").asString()),
                    gross.isNull() || gross.isMissingNode() ? null : gross.asDouble()));
        });
        JsonNode asOf = node.path("as_of");
        return new AnalysisParams(
                node.path("geometry"),
                node.path("area_ha").asDouble(),
                node.path("lat").asDouble(),
                node.path("lon").asDouble(),
                node.path("crop").asString(),
                LocalDate.parse(node.path("sowing").asString()),
                node.path("soil").asString(),
                node.path("method").asString(),
                cuts,
                asOf.isNull() || asOf.isMissingNode() ? null : LocalDate.parse(asOf.asString()),
                log);
    }
}
