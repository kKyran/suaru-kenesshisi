package kz.suaru.engine;

import java.time.LocalDate;

/** A reported irrigation. A null gross depth means the event refilled the root zone. */
public record IrrigationEvent(LocalDate date, Double grossM3Ha) {
}
