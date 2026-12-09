package kz.suaru.engine;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import tools.jackson.databind.json.JsonMapper;
import tools.jackson.databind.node.JsonNodeFactory;

/** Wheat and maize run through the full engine on a hot, dry synthetic season. */
class NewCropsTest {

    private static final LocalDate SOWING = LocalDate.of(2025, 4, 10);

    private static List<WeatherDay> drySeason(LocalDate from, LocalDate to) {
        List<WeatherDay> days = new ArrayList<>();
        for (LocalDate d = from; !d.isAfter(to); d = d.plusDays(1)) {
            days.add(new WeatherDay(d, 0.0, 6.0, 3.0, 25.0));
        }
        return days;
    }

    @ParameterizedTest
    @ValueSource(strings = {"wheat", "maize"})
    @SuppressWarnings("unchecked")
    void fullSeasonNeedsIrrigation(String cropName) {
        Crop crop = Catalog.CROPS.get(cropName);
        AnalysisParams params = new AnalysisParams(JsonNodeFactory.instance.objectNode(), 10, 42.3, 69.6,
                cropName, SOWING, "loam", "furrow", List.of(), null, List.of());
        LocalDate today = SOWING.plusDays(crop.seasonDays() + 30L);
        Map<String, Object> result = AnalysisEngine.compute(params,
                (lat, lon, start, stop, t) -> drySeason(start, stop), (g, s, e) -> null, today);

        assertEquals(crop.seasonDays(), ((List<?>) result.get("dates")).size());
        Map<String, Object> table = (Map<String, Object>) ((Map<String, Object>) result.get("methods")).get("table");
        Map<String, Object> summary = (Map<String, Object>) table.get("summary");
        assertTrue(((Number) summary.get("irrigations")).intValue() >= 4, summary.toString());
        // Dry ET0 of 6 mm/day at Kc ~1.15 needs several hundred mm in a season.
        assertTrue(((Number) summary.get("net_mm")).longValue() > 300, summary.toString());
        assertEquals("season_over", ((Map<String, Object>) result.get("advice")).get("status"));
        JsonMapper.builder().build().valueToTree(result);
    }

    @ParameterizedTest
    @ValueSource(strings = {"wheat", "maize"})
    void midSeasonAdviceIsProduced(String cropName) {
        AnalysisParams params = new AnalysisParams(JsonNodeFactory.instance.objectNode(), 10, 42.3, 69.6,
                cropName, SOWING, "loam", "drip", List.of(), null, List.of());
        Map<String, Object> result = AnalysisEngine.compute(params,
                (lat, lon, start, stop, t) -> drySeason(start, stop), (g, s, e) -> null, SOWING.plusDays(60));
        assertEquals("ok", ((Map<?, ?>) result.get("advice")).get("status"));
    }

    @org.junit.jupiter.api.Test
    void dryHarvestKcEndIsNotClimateAdjusted() {
        Crop wheat = Catalog.CROPS.get("wheat");
        double[] kc = KcModel.seasonCurve(drySeason(SOWING, SOWING.plusDays(wheat.seasonDays() - 1L)), wheat);
        assertEquals(wheat.kcEnd(), kc[kc.length - 1], 1e-12);
        Crop maize = Catalog.CROPS.get("maize");
        double[] maizeKc = KcModel.seasonCurve(drySeason(SOWING, SOWING.plusDays(maize.seasonDays() - 1L)), maize);
        assertTrue(maizeKc[maizeKc.length - 1] > maize.kcEnd(), "windy, dry air raises a green Kc end");
    }
}
