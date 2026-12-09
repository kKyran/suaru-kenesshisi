package kz.suaru.web;

import com.fasterxml.jackson.annotation.JsonProperty;
import java.time.LocalDate;
import java.util.List;
import tools.jackson.databind.JsonNode;

public record AnalysisRequest(
        String name,
        JsonNode geometry,
        String crop,
        LocalDate sowing,
        String soil,
        String method,
        List<LocalDate> cuts,
        @JsonProperty("as_of") LocalDate asOf,
        @JsonProperty("irrigation_log") List<Irrigation> irrigationLog) {

    public record Irrigation(LocalDate date, @JsonProperty("gross_m3_ha") Double grossM3Ha) {
    }
}
