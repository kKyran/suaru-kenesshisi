package kz.suaru.service;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

import java.time.LocalDate;
import java.util.List;
import kz.suaru.security.CurrentUser;
import kz.suaru.web.AnalysisRequest;
import kz.suaru.web.ApiException;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

/** Every check runs before the database is touched, so the service needs no database here. */
class AnalysisValidationTest {

    private static final JsonMapper MAPPER = JsonMapper.builder().build();
    private static final CurrentUser USER = new CurrentUser("u1", "Test", "+77011234567");
    // About 1.7 ha in Turkistan region.
    private static final JsonNode FIELD = MAPPER.readTree("""
            {"type":"Polygon","coordinates":[[[68.35,40.78],[68.3515,40.78],[68.3515,40.7810],[68.35,40.7810]]]}""");

    private final AnalysisService service = new AnalysisService(null, null, MAPPER, null, null, null);
    private final LocalDate today = LocalDate.now(AnalysisService.FARM_ZONE);
    private final LocalDate sowing = today.minusDays(40);

    @AfterEach
    void tearDown() {
        service.shutdown();
    }

    private AnalysisRequest request(String crop, JsonNode geometry, LocalDate sowingDate, List<LocalDate> cuts,
                                    List<AnalysisRequest.Irrigation> log) {
        return new AnalysisRequest("Егістік", geometry, crop, sowingDate, "loam", "drip", cuts, null, log);
    }

    private int status(AnalysisRequest request) {
        return assertThrows(ApiException.class, () -> service.create(request, USER)).status();
    }

    @Test
    void rejectsUnknownCropAndMissingName() {
        assertEquals(422, status(request("rice", FIELD, sowing, null, null)));
        assertEquals(422, status(new AnalysisRequest(" ", FIELD, "cotton", sowing, "loam", "drip", null, null, null)));
    }

    @Test
    void rejectsFieldsOutsideKazakhstanOrWrongSize() {
        JsonNode moscow = MAPPER.readTree("""
                {"type":"Polygon","coordinates":[[[37.6,55.7],[37.61,55.7],[37.61,55.71],[37.6,55.7]]]}""");
        JsonNode tiny = MAPPER.readTree("""
                {"type":"Polygon","coordinates":[[[68.35,40.78],[68.3501,40.78],[68.3501,40.7801],[68.35,40.78]]]}""");
        JsonNode line = MAPPER.readTree("""
                {"type":"Polygon","coordinates":[[[68.35,40.78],[68.36,40.78]]]}""");
        assertEquals(422, status(request("cotton", moscow, sowing, null, null)));
        assertEquals(422, status(request("cotton", tiny, sowing, null, null)));
        assertEquals(422, status(request("cotton", line, sowing, null, null)));
    }

    @Test
    void rejectsBadDates() {
        assertEquals(422, status(request("cotton", FIELD, today, null, null)));
        assertEquals(422, status(request("cotton", FIELD, LocalDate.of(2018, 4, 1), null, null)));
        assertEquals(422, status(request("cotton", FIELD, sowing,
                null, List.of(new AnalysisRequest.Irrigation(sowing.minusDays(1), 800.0)))));
        assertEquals(422, status(request("cotton", FIELD, sowing,
                null, List.of(new AnalysisRequest.Irrigation(sowing.plusDays(5), 9000.0)))));
    }

    @Test
    void cutsOnlyForAlfalfaAndWellSpaced() {
        LocalDate early = today.minusDays(200);
        assertEquals(422, status(request("cotton", FIELD, early, List.of(early.plusDays(70)), null)));
        assertEquals(422, status(request("alfalfa", FIELD, early, List.of(early.plusDays(30)), null)));
        assertEquals(422, status(request("alfalfa", FIELD, early,
                List.of(early.plusDays(70), early.plusDays(90)), null)));
    }
}
