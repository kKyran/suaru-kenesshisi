package kz.suaru.engine;

/** FAO-56 crop parameters (Tables 11, 12 and 22). */
public record Crop(
        String name,
        int initialDays,
        int developmentDays,
        int midDays,
        int lateDays,
        double kcIni,
        double kcMid,
        double kcEnd,
        double heightM,
        double rootMinM,
        double rootMaxM,
        double pTable,
        int irrigationCutoffDays) {

    public int seasonDays() {
        return initialDays + developmentDays + midDays + lateDays;
    }

    public int lateStart() {
        return initialDays + developmentDays + midDays;
    }
}
