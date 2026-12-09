package kz.suaru.engine;

import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.HashSet;
import java.util.List;
import java.util.Set;

/** Removes residual-cloud dips, then interpolates and smooths NDVI to a daily series. */
public final class NdviSeries {

    private static final int MEDIAN_WINDOW = 5;
    private static final int MEDIAN_MIN_VALUES = 3;
    private static final double MAX_DIP = 0.12;
    private static final int SMOOTH_WINDOW = 7;

    private NdviSeries() {
    }

    public record Daily(double[] values, Set<LocalDate> kept) {
    }

    public static Daily daily(List<NdviObservation> observations, List<LocalDate> dates) {
        List<NdviObservation> kept = new ArrayList<>();
        int half = MEDIAN_WINDOW / 2;
        for (int i = 0; i < observations.size(); i++) {
            int from = Math.max(0, i - half);
            int to = Math.min(observations.size() - 1, i + half);
            if (to - from + 1 < MEDIAN_MIN_VALUES) {
                continue;
            }
            double[] window = new double[to - from + 1];
            for (int j = from; j <= to; j++) {
                window[j - from] = observations.get(j).ndvi();
            }
            if (observations.get(i).ndvi() >= median(window) - MAX_DIP) {
                kept.add(observations.get(i));
            }
        }
        double[] xs = kept.stream().mapToDouble(o -> o.date().toEpochDay()).toArray();
        double[] ys = kept.stream().mapToDouble(NdviObservation::ndvi).toArray();
        double[] raw = new double[dates.size()];
        for (int i = 0; i < raw.length; i++) {
            raw[i] = Num.interpolate(dates.get(i).toEpochDay(), xs, ys);
        }
        Set<LocalDate> keptDates = new HashSet<>();
        kept.forEach(o -> keptDates.add(o.date()));
        return new Daily(centeredMean(raw), keptDates);
    }

    private static double[] centeredMean(double[] values) {
        int half = SMOOTH_WINDOW / 2;
        double[] out = new double[values.length];
        for (int i = 0; i < values.length; i++) {
            int from = Math.max(0, i - half);
            int to = Math.min(values.length - 1, i + half);
            double sum = 0;
            for (int j = from; j <= to; j++) {
                sum += values[j];
            }
            out[i] = sum / (to - from + 1);
        }
        return out;
    }

    private static double median(double[] values) {
        double[] sorted = values.clone();
        Arrays.sort(sorted);
        int middle = sorted.length / 2;
        return sorted.length % 2 == 1 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2;
    }
}
