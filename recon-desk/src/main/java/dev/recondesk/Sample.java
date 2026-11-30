package dev.recondesk;

import dev.recondesk.Models.*;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;
import java.util.List;

@Component
@ConditionalOnProperty(name="recon.sample",matchIfMissing=true)
class Sample implements ApplicationRunner {
    private final Ledger ledger;
    Sample(Ledger ledger) { this.ledger=ledger; }
    public void run(ApplicationArguments args) {
        var seed = new Import("华南直营店 · 周结清算", List.of(
            new Order("SO-701",23800L),new Order("SO-702",64000L),new Order("SO-703",128000L),
            new Order("SO-704",58000L),new Order("SO-705",26000L),new Order("SO-706",96000L)),
            List.of(new Payment("BN-81","SO-701",23800L),new Payment("BN-82","SO-702",62000L),
            new Payment("BN-83","SO-704",29000L),new Payment("BN-84","SO-704",29000L),
            new Payment("BN-85","SO-705",26000L),new Payment("BN-86","SO-706",96000L),
            new Payment("BN-87","SO-709",12000L)));
        ledger.enqueue(ledger.create("demo-v1",seed).id());
    }
}

