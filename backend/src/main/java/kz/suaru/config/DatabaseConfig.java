package kz.suaru.config;

import com.zaxxer.hikari.HikariConfig;
import com.zaxxer.hikari.HikariDataSource;
import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

@Configuration
public class DatabaseConfig {

    @Bean(destroyMethod = "close")
    public HikariDataSource dataSource(AppProperties properties) throws IOException {
        Path directory = Path.of(properties.dataDir()).toAbsolutePath().normalize();
        Files.createDirectories(directory);
        HikariConfig config = new HikariConfig();
        config.setJdbcUrl("jdbc:sqlite:" + directory.resolve("app.db")
                + "?busy_timeout=30000&transaction_mode=IMMEDIATE");
        config.setMaximumPoolSize(4);
        config.setPoolName("sqlite");
        return new HikariDataSource(config);
    }
}
