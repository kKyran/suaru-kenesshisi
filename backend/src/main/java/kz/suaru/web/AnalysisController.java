package kz.suaru.web;

import java.io.IOException;
import java.io.InputStream;
import java.util.List;
import java.util.Map;
import kz.suaru.security.CurrentUser;
import kz.suaru.service.AnalysisService;
import org.springframework.core.io.ClassPathResource;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import tools.jackson.databind.JsonNode;
import tools.jackson.databind.json.JsonMapper;

@RestController
@RequestMapping("/api")
public class AnalysisController {

    private final AnalysisService analyses;
    private final JsonMapper mapper;

    public AnalysisController(AnalysisService analyses, JsonMapper mapper) {
        this.analyses = analyses;
        this.mapper = mapper;
    }

    @PostMapping("/analyses")
    @ResponseStatus(HttpStatus.ACCEPTED)
    public Map<String, String> create(@RequestBody AnalysisRequest request, @AuthenticationPrincipal CurrentUser user) {
        return Map.of("id", analyses.create(request, user));
    }

    @GetMapping("/analyses")
    public List<Map<String, Object>> list(@AuthenticationPrincipal CurrentUser user) {
        return analyses.list(user);
    }

    @GetMapping("/analyses/{id}")
    public Map<String, Object> get(@PathVariable String id, @AuthenticationPrincipal CurrentUser user) {
        return analyses.get(id, user);
    }

    /** A shared demo parcel, never a user's field. */
    @GetMapping("/sample-field")
    public JsonNode sampleField() throws IOException {
        try (InputStream stream = new ClassPathResource("sample-field.geojson").getInputStream()) {
            return mapper.readTree(stream).path("geometry");
        }
    }
}
