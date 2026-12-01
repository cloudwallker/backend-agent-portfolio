package dev.recondesk;

import dev.recondesk.Models.*;
import java.time.LocalDate;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.TestExecutionListeners;
import org.springframework.test.context.support.DependencyInjectionTestExecutionListener;
import org.springframework.web.server.ResponseStatusException;
import static org.assertj.core.api.Assertions.*;

@SpringBootTest(properties={"spring.datasource.url=jdbc:h2:mem:shifts;DB_CLOSE_DELAY=-1","recon.worker=false","recon.sample=false"})
@TestExecutionListeners(DependencyInjectionTestExecutionListener.class)
class WatchHandoffsTest {
    @DynamicPropertySource static void identities(DynamicPropertyRegistry props) {
        String names="{\"日班\":\""+UUID.randomUUID()+"\",\"夜班\":\""+UUID.randomUUID()+"\"}";
        props.add("RECON_REVIEWERS_JSON",()->names);
    }
    @Autowired Ledger ledger;
    @Autowired Settlements statements;
    @Autowired ReceiptWatches watches;
    @Autowired WatchHandoffs handoffs;

    @Test void ownerChangesWithoutRewritingTheOriginalAppointment() {
        Reviewer day=new Reviewer("TOKEN","日班",true);
        Reviewer night=new Reviewer("TOKEN","夜班",true);
        String batch=ledger.create(UUID.randomUUID().toString(),new Import("月末应收",
            List.of(new Order("S-1",50000L)),List.of(),"QH","CARD","2026-11-30")).id();
        String id=statements.upload(new Settlements.Upload(batch,"CH-1",batch,"BN-1",
            List.of(new Settlements.Line("S-1",50000L,500L,"FEE-1")))).id();
        var due=LocalDate.parse("2026-12-02");
        var first=watches.open(id,new ReceiptWatches.Open(due,"等银行次日回单"),day);
        var move=new WatchHandoffs.Request(0,"夜班","日班休假，夜班续查");
        assertThatThrownBy(()->handoffs.transfer(id,move,night)).isInstanceOf(ResponseStatusException.class);
        var receipt=handoffs.transfer(id,move,day);
        assertThat(watches.due(batch,due)).singleElement().extracting(ReceiptWatches.Row::owner).isEqualTo("夜班");
        handoffs.transfer(id,new WatchHandoffs.Request(1,"日班","日班恢复值班"),night);
        assertThat(handoffs.transfer(id,move,day)).isEqualTo(receipt);
        assertThat(handoffs.state(id).revision()).isEqualTo(2);
        assertThat(watches.detail(id)).isEqualTo(first);
    }
}
