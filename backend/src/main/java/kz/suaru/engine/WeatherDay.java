package kz.suaru.engine;

import java.time.LocalDate;

public record WeatherDay(LocalDate date, double precipMm, double et0Mm, double wind10Ms, double rhMin) {
}
