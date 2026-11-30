package dev.recondesk;

import dev.recondesk.Models.*;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.HexFormat;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.Callable;
import java.util.concurrent.CyclicBarrier;
import java.util.concurrent.Executors;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.TestExecutionListeners;
import org.springframework.test.context.support.DependencyInjectionTestExecutionListener;
import org.springframework.web.server.ResponseStatusException;
import static org.assertj.core.api.Assertions.*;

@SpringBootTest(properties={"spring.datasource.url=jdbc:h2:mem:cross-day;DB_CLOSE_DELAY=-1","recon.worker=false","recon.sample=false"})
@TestExecutionListeners(DependencyInjectionTestExecutionListener.class)
class CrossDayTest {
    @Autowired Ledger ledger;
    @Autowired CrossDay cross;
    @Autowired ReconciliationWorker worker;
    @Autowired JdbcTemplate db;
    static final Reviewer PERSON=new Reviewer("TOKEN","晚班甲",true);
    static final String DAY="2027-04-30", NEXT="2027-05-01";
    String fresh() {return UUID.randomUUID().toString();}
    String batch(String name,String day,List<Order> orders,List<Payment> payments) {
        String id=ledger.create(fresh(),new Import(day,orders,payments,name,"CH",day)).id();
        ledger.enqueue(id);
        while (!"DONE".equals(ledger.detail(id).run().stage())) assertThat(worker.tick()).isTrue();
        return id;
    }
    CrossDayMatch pair(String scope) {
        String order=batch(scope,DAY,List.of(new Order("SO-A",58000L)),List.of());
        batch(scope,NEXT,List.of(),List.of(new Payment("BANK-9","SO-A",58000L)));
        return cross.view(order).candidates().get(0);
    }
    Confirmation request(CrossDayMatch pair) {
        return new Confirmation(pair.orderIssueId(),pair.paymentIssueId(),"次日回单与应收一致");
    }

    @Test void oldHashAndUndatedBatchStayUsableWithoutInventingScope() throws Exception {
        var legacy=new Import("旧",List.of(new Order("A",100L)),List.of());
        String key=fresh(), id=ledger.create(key,legacy).id();
        String oldJson="{\"name\":\"旧\",\"orders\":[{\"orderRef\":\"A\",\"amountCents\":100}],\"payments\":[]}";
        String expected=HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(oldJson.getBytes(StandardCharsets.UTF_8)));
        assertThat(db.queryForObject("SELECT payload_hash FROM batches WHERE id=?",String.class,id)).isEqualTo(expected);
        assertThat(ledger.create(key,legacy).id()).isEqualTo(id);
        assertThat(ledger.detail(id).batch().merchant()).isNull();
        assertThat(cross.view(id).candidates()).isEmpty();
        assertThatThrownBy(()->ledger.create(fresh(),new Import("不全",legacy.orders(),List.of(),"M",null,DAY)))
            .isInstanceOf(ResponseStatusException.class);
        assertThatThrownBy(()->ledger.create(fresh(),new Import("无效",legacy.orders(),List.of(),"M","C","2027-02-29")))
            .isInstanceOf(ResponseStatusException.class);
        assertThatThrownBy(()->ledger.create(key,new Import("旧",legacy.orders(),List.of(),"M","C",DAY)))
            .isInstanceOfSatisfying(ResponseStatusException.class,e->assertThat(e.getStatusCode().value()).isEqualTo(409));
    }

    @Test void confirmedLinkClosesFollowupAndPreservesSnapshotsAndSingleAuditOnReplay() {
        CrossDayMatch p=pair(fresh());
        var originalOrder=ledger.detail(p.orderBatchId()).entries();
        var originalPayment=ledger.detail(p.paymentBatchId()).entries();
        assertThatThrownBy(()->cross.confirm(request(p),ReviewAccess.DEMO)).isInstanceOfSatisfying(
            ResponseStatusException.class,e->assertThat(e.getStatusCode().value()).isEqualTo(403));
        CrossDayMatch done=cross.confirm(request(p),PERSON);
        assertThat(cross.confirm(request(p),PERSON)).isEqualTo(done);
        for (String id : List.of(p.orderBatchId(),p.paymentBatchId())) {
            assertThat(cross.view(id).candidates()).isEmpty();
            assertThat(cross.view(id).confirmed()).containsExactly(done);
            assertThat(ledger.detail(id).trace()).filteredOn(e->e.tool().equals("cross_day_confirm")).hasSize(1);
            assertThat(new String(ledger.handoff(id),StandardCharsets.UTF_8)).contains("跨日已核销",p.bankRef(),PERSON.reviewer());
        }
        assertThat(ledger.detail(p.orderBatchId()).entries()).isEqualTo(originalOrder);
        assertThat(ledger.detail(p.paymentBatchId()).entries()).isEqualTo(originalPayment);
        assertThatThrownBy(()->ledger.decide(p.paymentIssueId(),new Decision("APPROVE","常规复核"),PERSON))
            .isInstanceOfSatisfying(ResponseStatusException.class,e->assertThat(e.getStatusCode().value()).isEqualTo(409));
    }

    @Test void newlyImportedEvidenceInvalidatesCandidateBeforeItsJobRuns() {
        String scope=fresh();
        CrossDayMatch p=pair(scope);
        ledger.create(fresh(),new Import("补录",List.of(),List.of(new Payment("BANK-NEW","SO-A",1L)),scope,"CH","2027-05-02"));
        assertThat(cross.view(p.orderBatchId()).candidates()).isEmpty();
        assertThatThrownBy(()->cross.confirm(request(p),PERSON)).isInstanceOfSatisfying(
            ResponseStatusException.class,e->assertThat(e.getStatusCode().value()).isEqualTo(409));
    }

    @Test void dateAmountScopeAndSplitDoNotProduceFalseCandidates() {
        String scope=fresh();
        String order=batch(scope,DAY,List.of(new Order("SAME",50L),new Order("SPLIT",50L),new Order("AMOUNT",50L),
            new Order("EARLY",50L),new Order("OTHER",50L)),List.of());
        batch(scope,DAY,List.of(),List.of(new Payment("B1","SAME",50L)));
        batch(scope,NEXT,List.of(),List.of(new Payment("B2","SPLIT",20L),new Payment("B3","SPLIT",30L),new Payment("B4","AMOUNT",40L)));
        batch(scope,"2027-04-29",List.of(),List.of(new Payment("B5","EARLY",50L)));
        batch(fresh(),NEXT,List.of(),List.of(new Payment("B6","OTHER",50L)));
        assertThat(cross.view(order).candidates()).isEmpty();
    }

    @Test void approvalAndCrossDayConsumptionCannotBothCommit() throws Exception {
        CrossDayMatch p=pair(fresh());
        var pool=Executors.newFixedThreadPool(2);
        var gate=new CyclicBarrier(2);
        Callable<Boolean> approve=()->{gate.await();try {
            ledger.decide(p.paymentIssueId(),new Decision("ESCALATE","已转调查"),PERSON);return true;
        } catch(ResponseStatusException e) {assertThat(e.getStatusCode().value()).isEqualTo(409);return false;}};
        Callable<Boolean> link=()->{gate.await();try {
            cross.confirm(request(p),PERSON);return true;
        } catch(ResponseStatusException e) {assertThat(e.getStatusCode().value()).isEqualTo(409);return false;}};
        try {
            var results=pool.invokeAll(List.of(approve,link));
            boolean approved=results.get(0).get(), confirmed=results.get(1).get();
            assertThat(approved).isNotEqualTo(confirmed);
            assertThat(ledger.detail(p.paymentBatchId()).entries().get(0).decision()).isEqualTo(approved ? "ESCALATE" : "OPEN");
            assertThat(cross.view(p.orderBatchId()).confirmed()).hasSize(confirmed ? 1 : 0);
        } finally {pool.shutdownNow();}
    }
}

