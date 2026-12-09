package kz.suaru.engine;

import java.time.LocalDate;

public record BalanceDay(
        LocalDate date,
        double kc,
        double et0Mm,
        double precipMm,
        double effectiveRainMm,
        double etcMm,
        double ks,
        double rootM,
        double tawMm,
        double rawMm,
        double deepPercolationMm,
        double irrigationNetMm,
        double depletionMm) {
}
