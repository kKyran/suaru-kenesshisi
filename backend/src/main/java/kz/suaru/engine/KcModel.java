package kz.suaru.engine;

import java.time.LocalDate;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.List;
import java.util.function.ToDoubleFunction;

/** Crop coefficient curves from FAO-56 and from NDVI. */
public final class KcModel {

    private static final double WIND_10M_TO_2M = 0.748; // FAO-56 Eq. 47
    private static final int RISE_DAYS = 45;
    private static final int REGROWTH_DAYS = 25;
    private static final double KC_END_ADJUST_MIN = 0.45;

    private KcModel() {
    }

    /** FAO-56 Eq. 62: climate adjustment for arid, windy conditions. */
    static double adjust(double kc, double u2, double rhMin, double height) {
        double wind = Num.clip(u2, 1.0, 6.0);
        double humidity = Num.clip(rhMin, 20.0, 80.0);
        return kc + (0.04 * (wind - 2) - 0.004 * (humidity - 45)) * Math.pow(height / 3, 0.3);
    }

    public static double[] seasonCurve(List<WeatherDay> season, Crop crop) {
        int developmentEnd = crop.initialDays() + crop.developmentDays();
        int midEnd = crop.lateStart();
        int lateEnd = midEnd + crop.lateDays();
        double kcMid = adjustedFor(crop.kcMid(), season, developmentEnd, midEnd, crop);
        // FAO-56 Eq. 65 applies only when the crop is still green at harvest (Kc end >= 0.45).
        double kcEnd = crop.kcEnd() >= KC_END_ADJUST_MIN
                ? adjustedFor(crop.kcEnd(), season, midEnd, lateEnd, crop)
                : crop.kcEnd();
        double[] xs = {0, crop.initialDays(), developmentEnd, midEnd, lateEnd - 1};
        double[] ys = {crop.kcIni(), crop.kcIni(), kcMid, kcMid, kcEnd};
        return sample(season.size(), xs, ys);
    }

    /** Forage curve: Kc falls to kc_ini at each cut, then regrows to the adjusted mid value. */
    public static double[] cutCurve(List<WeatherDay> season, Crop crop, List<LocalDate> cuts) {
        int lateStart = crop.lateStart();
        double kcMid = adjustedFor(crop.kcMid(), season, crop.initialDays(), lateStart, crop);
        List<Double> xs = new ArrayList<>(List.of(0.0, (double) crop.initialDays(),
                (double) crop.initialDays() + RISE_DAYS));
        List<Double> ys = new ArrayList<>(List.of(crop.kcIni(), crop.kcIni(), kcMid));
        LocalDate first = season.get(0).date();
        for (LocalDate cut : cuts.stream().sorted().toList()) {
            int day = (int) ChronoUnit.DAYS.between(first, cut);
            if (!(xs.get(xs.size() - 1) < day && day < lateStart - 1)) {
                throw new IllegalArgumentException("Cut date " + cut + " is outside the modelled growth period");
            }
            xs.addAll(List.of((double) day, day + 1.0, day + 5.0, day + 5.0 + REGROWTH_DAYS));
            ys.addAll(List.of(kcMid, crop.kcIni(), crop.kcIni(), kcMid));
        }
        xs.add(Math.max(lateStart, xs.get(xs.size() - 1) + 1));
        ys.add(kcMid);
        xs.add(season.size() - 1.0);
        ys.add(crop.kcEnd());
        return sample(season.size(), toArray(xs), toArray(ys));
    }

    /** Kamble et al. (2013): Kc = 1.457 NDVI - 0.1725, bounded by the FAO crop curve. */
    public static double[] fromNdvi(double[] ndvi, double kcMin, double kcMax) {
        double[] kc = new double[ndvi.length];
        for (int i = 0; i < ndvi.length; i++) {
            kc[i] = Num.clip(1.457 * ndvi[i] - 0.1725, kcMin, kcMax);
        }
        return kc;
    }

    private static double adjustedFor(double kc, List<WeatherDay> season, int from, int to, Crop crop) {
        double u2 = mean(season, from, to, day -> day.wind10Ms() * WIND_10M_TO_2M);
        double rh = mean(season, from, to, WeatherDay::rhMin);
        return adjust(kc, u2, rh, crop.heightM());
    }

    private static double mean(List<WeatherDay> days, int from, int to, ToDoubleFunction<WeatherDay> value) {
        double sum = 0;
        for (int i = from; i < to; i++) {
            sum += value.applyAsDouble(days.get(i));
        }
        return sum / (to - from);
    }

    private static double[] sample(int size, double[] xs, double[] ys) {
        double[] out = new double[size];
        for (int i = 0; i < size; i++) {
            out[i] = Num.interpolate(i, xs, ys);
        }
        return out;
    }

    private static double[] toArray(List<Double> values) {
        return values.stream().mapToDouble(Double::doubleValue).toArray();
    }
}
