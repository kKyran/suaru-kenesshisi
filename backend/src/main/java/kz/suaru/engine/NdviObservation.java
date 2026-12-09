package kz.suaru.engine;

import java.time.LocalDate;

public record NdviObservation(LocalDate date, double ndvi) {
}
