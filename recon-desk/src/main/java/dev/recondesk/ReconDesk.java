package dev.recondesk;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.scheduling.annotation.EnableScheduling;

@SpringBootApplication
@EnableScheduling
public class ReconDesk {
    public static void main(String[] args) { SpringApplication.run(ReconDesk.class, args); }
}

