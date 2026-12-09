package kz.suaru.engine;

import java.util.Map;

/** Default agronomic values; calibrate them with local field data. */
public final class Catalog {

    public static final Map<String, Crop> CROPS = Map.of(
            "cotton", new Crop("cotton", 30, 50, 55, 45, 0.35, 1.18, 0.50, 1.3, 0.30, 1.20, 0.65, 30),
            // Establishing alfalfa; the late-season decline to dormancy is an assumption.
            "alfalfa", new Crop("alfalfa", 15, 105, 30, 60, 0.40, 1.20, 0.50, 0.7, 0.30, 1.50, 0.55, 30),
            // FAO-56 Table 11, spring wheat at 35-45 N; harvested dry, so Kc end is not climate-adjusted.
            "wheat", new Crop("wheat", 20, 25, 60, 30, 0.30, 1.15, 0.25, 1.0, 0.30, 1.20, 0.55, 25),
            // FAO-56 Table 11, grain maize (Spain, California); Kc end for harvest at high grain moisture.
            "maize", new Crop("maize", 30, 40, 50, 30, 0.30, 1.20, 0.60, 2.0, 0.30, 1.20, 0.55, 20));

    public static final Map<String, Soil> SOILS = Map.of(
            "sandy_loam", new Soil("sandy_loam", 0.18, 0.08),
            "loam", new Soil("loam", 0.25, 0.12),
            "silt_loam", new Soil("silt_loam", 0.29, 0.15),
            "clay_loam", new Soil("clay_loam", 0.32, 0.20));

    public static final Map<String, Double> EFFICIENCY = Map.of(
            "furrow", 0.55,
            "sprinkler", 0.75,
            "drip", 0.90);

    private Catalog() {
    }
}
