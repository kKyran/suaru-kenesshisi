package kz.suaru.engine;

import java.time.LocalDate;
import java.util.List;

public interface WeatherSource {

    List<WeatherDay> load(double lat, double lon, LocalDate start, LocalDate stop, LocalDate today);
}
