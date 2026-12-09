package kz.suaru.engine;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/** FAO-56 daily root-zone water balance. */
public final class WaterBalance {

    private WaterBalance() {
    }

    /**
     * Assumes a full soil profile after pre-sowing irrigation.
     *
     * @param autoUntil last day index with automatic irrigation, or null for the whole season
     * @param irrigationLog actual net depths in mm; a null depth means the root zone was refilled
     */
    public static List<BalanceDay> simulate(List<WeatherDay> weather, Crop crop, Soil soil, double[] kc,
                                            Integer autoUntil, Map<LocalDate, Double> irrigationLog) {
        int initial = crop.initialDays();
        int development = crop.developmentDays();
        int cutoff = crop.seasonDays() - crop.irrigationCutoffDays();
        List<BalanceDay> rows = new ArrayList<>(weather.size());
        double depletion = 0;

        for (int i = 0; i < weather.size(); i++) {
            WeatherDay day = weather.get(i);
            double rootFraction = Num.clip((i - initial * 0.3) / (initial + development - initial * 0.3), 0, 1);
            double root = crop.rootMinM() + rootFraction * (crop.rootMaxM() - crop.rootMinM());
            double taw = 1000 * (soil.thetaFc() - soil.thetaWp()) * root;
            double etcPotential = kc[i] * day.et0Mm();
            double p = Num.clip(crop.pTable() + 0.04 * (5 - etcPotential), 0.1, 0.8);
            double raw = p * taw;

            // FAO-56: daily rain below 20% of ET0 evaporates and is ignored.
            double rain = day.precipMm() >= 0.2 * day.et0Mm() ? day.precipMm() : 0.0;
            double afterRain = depletion - rain;
            double percolation = Math.max(-afterRain, 0.0);
            afterRain = Math.max(afterRain, 0.0);

            double ks = Num.clip((taw - afterRain) / ((1 - p) * taw), 0, 1);
            double etc = Math.min(ks * etcPotential, Math.max(taw - afterRain, 0.0));
            double depletionEnd = afterRain + etc;

            double irrigation = 0.0;
            if (irrigationLog != null && irrigationLog.containsKey(day.date())) {
                Double amount = irrigationLog.get(day.date());
                irrigation = amount == null ? depletionEnd : amount;
                percolation += Math.max(irrigation - depletionEnd, 0.0);
                depletionEnd = Math.max(depletionEnd - irrigation, 0.0);
            } else if (i < cutoff && (autoUntil == null || i <= autoUntil) && depletionEnd >= raw) {
                irrigation = depletionEnd;
                depletionEnd = 0.0;
            }

            rows.add(new BalanceDay(day.date(), kc[i], day.et0Mm(), day.precipMm(), rain, etc, ks, root, taw, raw,
                    percolation, irrigation, depletionEnd));
            depletion = depletionEnd;
        }
        return rows;
    }
}
