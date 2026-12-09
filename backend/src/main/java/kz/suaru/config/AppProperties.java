package kz.suaru.config;

import org.springframework.boot.context.properties.ConfigurationProperties;

@ConfigurationProperties("app")
public record AppProperties(String dataDir, boolean cookieSecure, String ndviServiceUrl) {
}
