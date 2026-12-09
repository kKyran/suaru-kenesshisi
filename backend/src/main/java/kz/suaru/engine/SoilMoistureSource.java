package kz.suaru.engine;

import java.time.LocalDate;
import tools.jackson.databind.JsonNode;

/** ML forecast of root-zone soil moisture (ERA5-Land, rain-fed) around the advice date. */
public interface SoilMoistureSource {

    /** Returns the service payload; its "status" is "ok", "out_of_season" or "no_data". */
    JsonNode forecast(double lat, double lon, LocalDate asOf, LocalDate today);
}
