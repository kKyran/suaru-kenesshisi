package kz.suaru.engine;

import java.time.LocalDate;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** Runs the season analysis with both Kc methods and builds the irrigation advice. */
public final class AnalysisEngine {

    private static final int MIN_ADVICE_OBSERVATIONS = 3;

    private AnalysisEngine() {
    }

    public static Map<String, Object> compute(AnalysisParams params, WeatherSource weatherSource,
                                              NdviSource ndviSource, LocalDate today) {
        Crop crop = Catalog.CROPS.get(params.crop());
        Soil soil = Catalog.SOILS.get(params.soil());
        double efficiency = Catalog.EFFICIENCY.get(params.method());
        LocalDate start = params.sowing();
        LocalDate end = start.plusDays(crop.seasonDays() - 1L);
        LocalDate asOf = params.asOf() == null ? today : params.asOf();
        LocalDate stop = earlier(end, today.plusDays(6));

        List<WeatherDay> weather = weatherSource.load(params.lat(), params.lon(), start, stop, today);
        List<WeatherDay> season = filledSeason(weather, start, end);
        double[] tableKc = "alfalfa".equals(crop.name())
                ? KcModel.cutCurve(season, crop, params.cuts())
                : KcModel.seasonCurve(season, crop);
        double kcMax = Arrays.stream(tableKc).max().orElseThrow();

        // Season charts show observed days only; forecast days appear in the advice.
        LocalDate historyEnd = earlier(end, today.minusDays(1));
        int historySize = Math.min((int) ChronoUnit.DAYS.between(start, historyEnd) + 1, weather.size());
        List<WeatherDay> history = weather.subList(0, historySize);
        List<LocalDate> historyDates = history.stream().map(WeatherDay::date).toList();
        List<BalanceDay> table = WaterBalance.simulate(history, crop, soil,
                Arrays.copyOf(tableKc, historySize), null, null);

        List<NdviObservation> observations = ndviSource.fetch(params.geometry(), start, earlier(end, today));
        Map<String, Object> ndviMethod = null;
        List<Double> ndviDaily = new ArrayList<>();
        List<Map<String, Object>> ndviObs = new ArrayList<>();
        if (observations != null) {
            NdviSeries.Daily daily = NdviSeries.daily(observations, historyDates);
            List<BalanceDay> satellite = WaterBalance.simulate(history, crop, soil,
                    KcModel.fromNdvi(daily.values(), crop.kcIni(), kcMax), null, null);
            ndviMethod = methodPayload(satellite, efficiency, params.areaHa(), daily.values());
            for (double value : daily.values()) {
                ndviDaily.add(Num.seriesRound(value, 3));
            }
            for (NdviObservation observation : observations) {
                Map<String, Object> item = new LinkedHashMap<>();
                item.put("date", observation.date().toString());
                item.put("ndvi", Num.round(observation.ndvi(), 3));
                item.put("used", daily.kept().contains(observation.date()));
                ndviObs.add(item);
            }
        }

        Map<String, Object> advice = new LinkedHashMap<>();
        if (asOf.isAfter(end)) {
            advice.put("status", "season_over");
            advice.put("as_of", asOf.toString());
        } else {
            advice = buildAdvice(params, weather, season, tableKc, kcMax, observations, crop, soil, efficiency,
                    asOf, today);
        }

        Map<String, Object> field = new LinkedHashMap<>();
        field.put("area_ha", Num.round(params.areaHa(), 2));
        field.put("lat", Num.round(params.lat(), 5));
        field.put("lon", Num.round(params.lon(), 5));
        Map<String, Object> seasonInfo = new LinkedHashMap<>();
        seasonInfo.put("start", start.toString());
        seasonInfo.put("end", end.toString());
        Map<String, Object> weatherInfo = new LinkedHashMap<>();
        weatherInfo.put("et0_mm", Num.round(history.stream().mapToDouble(WeatherDay::et0Mm).sum()));
        weatherInfo.put("precip_mm", Num.round(history.stream().mapToDouble(WeatherDay::precipMm).sum()));
        Map<String, Object> methods = new LinkedHashMap<>();
        methods.put("ndvi", ndviMethod);
        methods.put("table", methodPayload(table, efficiency, params.areaHa(), null));

        Map<String, Object> result = new LinkedHashMap<>();
        result.put("field", field);
        result.put("season", seasonInfo);
        result.put("weather", weatherInfo);
        result.put("dates", historyDates.stream().map(LocalDate::toString).toList());
        result.put("ndvi_daily", ndviDaily);
        result.put("ndvi_obs", ndviObs);
        result.put("advice", advice);
        result.put("methods", methods);
        return result;
    }

    private static Map<String, Object> buildAdvice(AnalysisParams params, List<WeatherDay> weather,
                                                   List<WeatherDay> season, double[] tableKc, double kcMax,
                                                   List<NdviObservation> observations, Crop crop, Soil soil,
                                                   double efficiency, LocalDate asOf, LocalDate today) {
        Map<LocalDate, Double> log = null;
        if (!params.irrigationLog().isEmpty()) {
            log = new LinkedHashMap<>();
            for (IrrigationEvent event : params.irrigationLog()) {
                log.put(event.date(), event.grossM3Ha() == null ? null : event.grossM3Ha() / 10 * efficiency);
            }
        }
        Map<String, Object> ndviAdvice = null;
        String lastObservation = null;
        if (observations != null) {
            // Only imagery available on the advice date may influence the decision.
            List<NdviObservation> known = observations.stream().filter(o -> !o.date().isAfter(asOf)).toList();
            if (known.size() >= MIN_ADVICE_OBSERVATIONS) {
                List<LocalDate> seasonDates = season.stream().map(WeatherDay::date).toList();
                double[] kcAsOf = KcModel.fromNdvi(NdviSeries.daily(known, seasonDates).values(), crop.kcIni(), kcMax);
                ndviAdvice = AdviceEngine.advise(weather, kcAsOf, crop, soil, asOf, log, efficiency, params.areaHa());
                lastObservation = known.get(known.size() - 1).date().toString();
            }
        }
        Map<String, Object> methods = new LinkedHashMap<>();
        methods.put("ndvi", ndviAdvice);
        methods.put("table", AdviceEngine.advise(weather, tableKc, crop, soil, asOf, log, efficiency, params.areaHa()));
        Map<String, Object> advice = new LinkedHashMap<>();
        advice.put("status", "ok");
        advice.put("as_of", asOf.toString());
        advice.put("replay", asOf.isBefore(today));
        advice.put("last_ndvi_date", lastObservation);
        advice.put("uses_log", log != null);
        advice.put("methods", methods);
        return advice;
    }

    /** Full-season frame for Kc adjustment; unseen wind and humidity use the observed mean. */
    private static List<WeatherDay> filledSeason(List<WeatherDay> weather, LocalDate start, LocalDate end) {
        double wind = weather.stream().mapToDouble(WeatherDay::wind10Ms).average().orElseThrow();
        double humidity = weather.stream().mapToDouble(WeatherDay::rhMin).average().orElseThrow();
        List<WeatherDay> season = new ArrayList<>(weather);
        for (LocalDate day = start.plusDays(weather.size()); !day.isAfter(end); day = day.plusDays(1)) {
            season.add(new WeatherDay(day, Double.NaN, Double.NaN, wind, humidity));
        }
        return season;
    }

    private static Map<String, Object> methodPayload(List<BalanceDay> frame, double efficiency, double areaHa,
                                                     double[] ndvi) {
        double etc = 0;
        double net = 0;
        double gross = 0;
        double cumulativeValue = 0;
        int irrigations = 0;
        List<Map<String, Object>> schedule = new ArrayList<>();
        List<Double> kc = new ArrayList<>();
        List<Double> depletion = new ArrayList<>();
        List<Double> raw = new ArrayList<>();
        List<Double> taw = new ArrayList<>();
        List<Double> cumulative = new ArrayList<>();
        for (int i = 0; i < frame.size(); i++) {
            BalanceDay day = frame.get(i);
            etc += day.etcMm();
            gross += day.irrigationNetMm() / efficiency * 10;
            cumulativeValue += day.irrigationNetMm();
            kc.add(Num.seriesRound(day.kc(), 3));
            depletion.add(Num.seriesRound(day.depletionMm(), 1));
            raw.add(Num.seriesRound(day.rawMm(), 1));
            taw.add(Num.seriesRound(day.tawMm(), 1));
            cumulative.add(Num.seriesRound(cumulativeValue, 1));
            if (day.irrigationNetMm() > 0) {
                irrigations++;
                net += day.irrigationNetMm();
                Map<String, Object> event = new LinkedHashMap<>();
                event.put("date", day.date().toString());
                event.put("kc", Num.round(day.kc(), 2));
                event.put("net_mm", Num.round(day.irrigationNetMm()));
                event.put("gross_m3_ha", Num.round(day.irrigationNetMm() / efficiency * 10));
                if (ndvi != null) {
                    event.put("ndvi", Num.seriesRound(ndvi[i], 2));
                }
                schedule.add(event);
            }
        }
        Map<String, Object> summary = new LinkedHashMap<>();
        summary.put("etc_mm", Num.round(etc));
        summary.put("irrigations", irrigations);
        summary.put("net_mm", Num.round(net));
        summary.put("gross_m3_ha", Num.round(gross));
        summary.put("gross_m3_field", Num.round(gross * areaHa));
        Map<String, Object> daily = new LinkedHashMap<>();
        daily.put("kc", kc);
        daily.put("depletion", depletion);
        daily.put("raw", raw);
        daily.put("taw", taw);
        daily.put("cumulative", cumulative);
        Map<String, Object> payload = new LinkedHashMap<>();
        payload.put("summary", summary);
        payload.put("schedule", schedule);
        payload.put("daily", daily);
        return payload;
    }

    private static LocalDate earlier(LocalDate first, LocalDate second) {
        return first.isBefore(second) ? first : second;
    }
}
