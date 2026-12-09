package kz.suaru.engine;

import java.time.LocalDate;
import java.time.format.DateTimeFormatter;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/** Turns the water balance and seven-day weather into one irrigation decision. */
public final class AdviceEngine {

    private static final int HORIZON_DAYS = 7;
    private static final int RAIN_WINDOW_DAYS = 3;
    private static final double MIN_POSTPONE_RAIN_MM = 10.0;
    private static final DateTimeFormatter DAY_MONTH = DateTimeFormatter.ofPattern("dd.MM");

    private AdviceEngine() {
    }

    public static Map<String, Object> advise(List<WeatherDay> weather, double[] seasonKc, Crop crop, Soil soil,
                                             LocalDate asOf, Map<LocalDate, Double> irrigationLog,
                                             double efficiency, double areaHa) {
        LocalDate start = weather.get(0).date();
        int todayIndex = (int) ChronoUnit.DAYS.between(start, asOf);
        int lastIndex = Math.min(todayIndex + HORIZON_DAYS - 1, weather.size() - 1);
        List<WeatherDay> horizon = weather.subList(0, lastIndex + 1);

        Map<LocalDate, Double> log = null;
        if (irrigationLog != null) {
            log = new LinkedHashMap<>();
            for (Map.Entry<LocalDate, Double> entry : irrigationLog.entrySet()) {
                if (!entry.getKey().isAfter(asOf)) {
                    log.put(entry.getKey(), entry.getValue());
                }
            }
        }
        List<BalanceDay> frame = WaterBalance.simulate(horizon, crop, soil, Arrays.copyOf(seasonKc, horizon.size()),
                log == null ? todayIndex - 1 : -1, log);
        List<BalanceDay> upcoming = frame.subList(todayIndex, frame.size());
        BalanceDay now = upcoming.get(0);
        LocalDate lastAllowed = start.plusDays(crop.seasonDays() - crop.irrigationCutoffDays() - 1L);

        BalanceDay due = upcoming.stream()
                .filter(day -> day.depletionMm() >= day.rawMm() && !day.date().isAfter(lastAllowed))
                .findFirst().orElse(null);
        String action;
        double rainMm = 0;
        if (asOf.isAfter(lastAllowed)) {
            action = "stop";
            due = null;
        } else if (due == null) {
            action = "wait";
        } else {
            long days = ChronoUnit.DAYS.between(asOf, due.date());
            action = days == 0 ? "today" : days == 1 ? "tomorrow" : "in_days";
            LocalDate windowEnd = due.date().plusDays(RAIN_WINDOW_DAYS - 1L);
            for (BalanceDay day : upcoming) {
                if (!day.date().isBefore(due.date()) && !day.date().isAfter(windowEnd)) {
                    rainMm += day.effectiveRainMm();
                }
            }
            boolean stressed = due.ks() < 0.8;
            if (days <= 2 && !stressed && rainMm >= Math.max(MIN_POSTPONE_RAIN_MM, 0.5 * due.depletionMm())) {
                action = "postpone";
            }
        }

        long daysUntil = due == null ? 0 : ChronoUnit.DAYS.between(asOf, due.date());
        String[] message = message(action, due, daysUntil, rainMm);
        boolean recommend = List.of("today", "tomorrow", "in_days").contains(action);
        double net = recommend ? due.depletionMm() : 0.0;
        double gross = net / efficiency * 10;

        List<Map<String, Object>> days = new ArrayList<>();
        for (BalanceDay day : upcoming) {
            Map<String, Object> item = new LinkedHashMap<>();
            item.put("date", day.date().toString());
            item.put("rain_mm", Num.round(day.precipMm(), 1));
            item.put("et0_mm", Num.round(day.et0Mm(), 1));
            item.put("etc_mm", Num.round(day.etcMm(), 1));
            item.put("depletion_mm", Num.round(day.depletionMm(), 1));
            item.put("raw_mm", Num.round(day.rawMm(), 1));
            days.add(item);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("action", action);
        out.put("title", message[0]);
        out.put("detail", message[1]);
        out.put("due_date", recommend ? due.date().toString() : null);
        out.put("net_mm", Num.round(net));
        out.put("gross_m3_ha", Num.round(gross));
        out.put("gross_m3_field", Num.round(gross * areaHa));
        out.put("depletion_mm", Num.round(now.depletionMm(), 1));
        out.put("raw_mm", Num.round(now.rawMm(), 1));
        out.put("taw_mm", Num.round(now.tawMm(), 1));
        out.put("water_used_pct", Math.min(Math.max(Num.round(now.depletionMm() / now.rawMm() * 100), 0), 999));
        out.put("days", days);
        return out;
    }

    private static String[] message(String action, BalanceDay due, long days, double rainMm) {
        return switch (action) {
            case "stop" -> new String[] {"Суару кезеңі аяқталды", "Жинауға жақын кезеңде суару ұсынылмайды."};
            case "wait" -> new String[] {"Суарудың қажеті жоқ",
                    "Алдағы 7 күнде топырақ ылғалы жеткілікті болады деп есептелді."};
            case "postpone" -> new String[] {"Суаруды кейінге қалдырыңыз", "Жақын күндері шамамен "
                    + Num.round(rainMm) + " мм жауын күтіледі. Жауыннан кейін кеңесті қайта тексеріңіз."};
            case "today" -> new String[] {"Бүгін суарыңыз", "Топырақтағы су тапшылығы суару шегіне жетті."};
            case "tomorrow" -> new String[] {"Ертең суарыңыз", "Су тапшылығы ертең суару шегіне жетеді."};
            default -> new String[] {days + " күннен кейін суарыңыз",
                    "Су тапшылығы " + due.date().format(DAY_MONTH) + " күні суару шегіне жетеді."};
        };
    }
}
