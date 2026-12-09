package kz.suaru.engine;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.io.InputStream;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.TreeSet;
import java.util.stream.Stream;
import org.junit.jupiter.api.DynamicTest;
import org.junit.jupiter.api.TestFactory;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

/** The Java engine must reproduce every reference result of the original Python engine. */
class GoldenParityTest {

    private static final double TOLERANCE = 1e-6;
    private final JsonMapper mapper = JsonMapper.builder().build();

    @TestFactory
    Stream<DynamicTest> matchesPythonReference() throws IOException {
        JsonNode data;
        try (InputStream stream = getClass().getResourceAsStream("/golden/cases.json")) {
            data = mapper.readTree(stream);
        }
        List<DynamicTest> tests = new ArrayList<>();
        for (JsonNode testCase : data.path("cases")) {
            String field = testCase.path("field").asString();
            List<WeatherDay> weather = weather(data.path("weather").path(field));
            List<NdviObservation> observations = observations(data.path("observations").path(field));
            tests.add(DynamicTest.dynamicTest(testCase.path("name").asString(), () -> {
                WeatherSource weatherSource = (lat, lon, start, stop, today) -> weather.stream()
                        .filter(d -> !d.date().isBefore(start) && !d.date().isAfter(stop)).toList();
                NdviSource ndviSource = (geometry, start, end) -> {
                    List<NdviObservation> found = observations.stream()
                            .filter(o -> !o.date().isBefore(start) && !o.date().isAfter(end)).toList();
                    return found.size() < 5 ? null : found;
                };
                Map<String, Object> actual = AnalysisEngine.compute(AnalysisParams.fromJson(testCase.path("params")),
                        weatherSource, ndviSource, LocalDate.parse(testCase.path("today").asString()));
                assertSame("$", testCase.path("expected"), mapper.valueToTree(actual));
            }));
        }
        assertEquals(24, tests.size());
        return tests.stream();
    }

    private static List<WeatherDay> weather(JsonNode rows) {
        List<WeatherDay> days = new ArrayList<>();
        rows.forEach(r -> days.add(new WeatherDay(LocalDate.parse(r.path("date").asString()),
                r.path("precip").asDouble(), r.path("et0").asDouble(), r.path("wind").asDouble(), r.path("rh").asDouble())));
        return days;
    }

    private static List<NdviObservation> observations(JsonNode rows) {
        List<NdviObservation> out = new ArrayList<>();
        rows.forEach(r -> out.add(new NdviObservation(LocalDate.parse(r.path("date").asString()), r.path("ndvi").asDouble())));
        return out;
    }

    private static void assertSame(String path, JsonNode expected, JsonNode actual) {
        if (expected.isNumber() && actual.isNumber()) {
            assertTrue(Math.abs(expected.asDouble() - actual.asDouble()) <= TOLERANCE,
                    path + ": expected " + expected + ", got " + actual);
        } else if (expected.isObject() && actual.isObject()) {
            assertEquals(new TreeSet<>(expected.propertyNames()), new TreeSet<>(actual.propertyNames()), path);
            for (String name : expected.propertyNames()) {
                assertSame(path + "." + name, expected.get(name), actual.get(name));
            }
        } else if (expected.isArray() && actual.isArray()) {
            assertEquals(expected.size(), actual.size(), path + " size");
            for (int i = 0; i < expected.size(); i++) {
                assertSame(path + "[" + i + "]", expected.get(i), actual.get(i));
            }
        } else {
            assertEquals(expected, actual, path);
        }
    }
}
