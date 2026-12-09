package kz.suaru.engine;

import java.math.BigDecimal;
import java.math.RoundingMode;

/** Rounding and interpolation helpers. */
public final class Num {

    private Num() {
    }

    public static double clip(double value, double low, double high) {
        return Math.min(Math.max(value, low), high);
    }

    /** Exact decimal half-even rounding. */
    public static double round(double value, int digits) {
        return new BigDecimal(value).setScale(digits, RoundingMode.HALF_EVEN).doubleValue();
    }

    public static long round(double value) {
        return new BigDecimal(value).setScale(0, RoundingMode.HALF_EVEN).longValue();
    }

    /** Fast series rounding: scale, round to nearest even integer, unscale. */
    public static double seriesRound(double value, int digits) {
        double scale = Math.pow(10, digits);
        return Math.rint(value * scale) / scale;
    }

    public static double interpolate(double x, double[] xs, double[] ys) {
        if (x <= xs[0]) {
            return ys[0];
        }
        int last = xs.length - 1;
        if (x >= xs[last]) {
            return ys[last];
        }
        int index = 0;
        while (x >= xs[index + 1]) {
            index++;
        }
        double slope = (ys[index + 1] - ys[index]) / (xs[index + 1] - xs[index]);
        return slope * (x - xs[index]) + ys[index];
    }
}
