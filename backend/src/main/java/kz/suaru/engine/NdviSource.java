package kz.suaru.engine;

import java.time.LocalDate;
import java.util.List;
import tools.jackson.databind.JsonNode;

public interface NdviSource {

    /** Returns clear observations, or null when there are too few for this field. */
    List<NdviObservation> fetch(JsonNode geometry, LocalDate start, LocalDate end);
}
