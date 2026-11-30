package dev.recondesk;

import dev.recondesk.Models.*;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.server.ResponseStatusException;
import java.util.*;
import java.util.concurrent.*;
import static org.assertj.core.api.Assertions.*;

@SpringBootTest(properties={"spring.datasource.url=jdbc:h2:mem:ledger-test;DB_CLOSE_DELAY=-1","recon.worker=false","recon.sample=false"})
@org.springframework.test.context.TestExecutionListeners(org.springframework.test.context.support.DependencyInjectionTestExecutionListener.class)
class LedgerTest {
    @Autowired Ledger ledger;
    @Autowired ReconciliationWorker worker;
    @Autowired JdbcTemplate db;

    Import sample() {
        return new Import("门店日结", List.of(new Order("A",100L),new Order("B",200L),new Order("C",500L),new Order("D",700L)),
          List.of(new Payment("p1","A",100L),new Payment("p2","C",499L),new Payment("p3","D",300L),
            new Payment("p4","D",400L),new Payment("p5","X",20L)));
    }
    String create(Import payload) { return ledger.create(UUID.randomUUID().toString(),payload).id(); }
    void complete(String id) {
        ledger.enqueue(id);
        for (int i=0;i<20 && !"DONE".equals(ledger.detail(id).run().stage());i++) worker.tick();
        assertThat(ledger.detail(id).run().stage()).isEqualTo("DONE");
    }
    <T> List<T> concurrent(int n, Callable<T> fn) throws Exception {
        var pool=Executors.newFixedThreadPool(n);
        var barrier=new CyclicBarrier(n);
        try {
            var jobs=new ArrayList<Future<T>>();
            for(int i=0;i<n;i++) jobs.add(pool.submit(()->{barrier.await(10,TimeUnit.SECONDS);return fn.call();}));
            var values=new ArrayList<T>();
            for(var j:jobs) values.add(j.get(20,TimeUnit.SECONDS));
            return values;
        } finally { pool.shutdownNow(); }
    }
    @Test void classifiesBothSidesAndKeepsIndividualReceipts() {
        String id=create(sample());complete(id);
        var result=ledger.detail(id);
        assertThat(result.entries()).extracting(Entry::kind).containsExactlyInAnyOrder("MATCH","ORPHAN","MISSING","MULTIPLE","AMOUNT");
        var split=result.entries().stream().filter(e->e.kind().equals("MULTIPLE")).findFirst().orElseThrow();
        assertThat(split.receipts()).isEqualTo(2);
        assertThat(split.receivedCents()).isEqualTo(split.expectedCents());
        assertThat(result.trace()).extracting(Event::tool).containsExactly("import_batch","enqueue","compare_ledgers","choose_route","open_cases");
    }
    @Test void balancedBatchSkipsCaseTool() {
        String id=create(new Import("准确",List.of(new Order("a",100L)),List.of(new Payment("b","a",100L))));
        complete(id);
        assertThat(ledger.detail(id).trace()).extracting(Event::tool).doesNotContain("open_cases");
    }
    @Test void rejectDuplicatesAndInvalidMoneyWithoutPartialBatch() {
        int before=ledger.all().size();
        assertThatThrownBy(()->create(new Import("错误",List.of(new Order("a",1L),new Order("a",1L)),List.of()))).isInstanceOf(ResponseStatusException.class);
        assertThatThrownBy(()->create(new Import("错误",List.of(),List.of(new Payment("p","q",0L))))).isInstanceOf(ResponseStatusException.class);
        assertThat(ledger.all()).hasSize(before);
    }
    @Test void concurrentImportAndEnqueueReuseOneResult() throws Exception {
        String key=UUID.randomUUID().toString();
        var ids=concurrent(8,()->ledger.create(key,sample()).id());
        assertThat(new HashSet<>(ids)).hasSize(1);
        String id=ids.get(0);
        assertThat(new HashSet<>(concurrent(8,()->ledger.enqueue(id).id()))).hasSize(1);
        concurrent(8,()->{for(int i=0;i<5;i++)worker.tick();return true;});
        assertThat(ledger.detail(id).trace()).extracting(Event::tool)
          .containsExactly("import_batch","enqueue","compare_ledgers","choose_route","open_cases");
        assertThatThrownBy(()->ledger.create(key,new Import("另一个",sample().orders(),sample().payments())))
          .isInstanceOfSatisfying(ResponseStatusException.class,e->assertThat(e.getStatusCode().value()).isEqualTo(409));
    }
    @Test void racingReviewersProduceOneDecisionAndReplayIsSafe() throws Exception {
        String id=create(sample());complete(id);
        String issue=ledger.detail(id).entries().get(0).issueId();
        var decisions=concurrent(8,()->{
            String note=UUID.randomUUID().toString();
            try {ledger.decide(issue,new Decision("APPROVE",note),ReviewAccess.DEMO);return note;}
            catch(ResponseStatusException e){assertThat(e.getStatusCode().value()).isEqualTo(409);return "";}
        });
        var winners=decisions.stream().filter(s->!s.isEmpty()).toList();
        assertThat(winners).hasSize(1);
        ledger.decide(issue,new Decision("APPROVE",winners.get(0)),ReviewAccess.DEMO);
        assertThat(ledger.detail(id).trace()).filteredOn(ev->"human_decision".equals(ev.tool())).hasSize(1);
    }
    @Test void simultaneousReviewersSubmittingIdenticalDecisionKeepSingleOwner() throws Exception {
        String id=create(sample());
        complete(id);
        String issue=ledger.detail(id).entries().get(0).issueId();
        var approvals=concurrent(8,()->{
            var identity=new Reviewer("TOKEN",UUID.randomUUID().toString(),true);
            try {
                ledger.decide(issue,new Decision("ESCALATE","转交调查"),identity);
                return identity.reviewer();
            } catch (ResponseStatusException e) {
                assertThat(e.getStatusCode().value()).isEqualTo(409);
                return "";
            }
        });
        var winners=approvals.stream().filter(s->!s.isEmpty()).toList();
        assertThat(winners).hasSize(1);
        var result=ledger.detail(id);
        assertThat(result.entries().get(0).reviewedBy()).isEqualTo(winners.get(0));
        assertThat(result.trace()).filteredOn(ev->ev.tool().equals("human_decision")).hasSize(1);
    }
    @Test void failedToolRollsBackPartialOutputAndResumesFromCheckpoint() {
        String id=create(sample());ledger.enqueue(id);
        db.execute("ALTER TABLE audit ADD CONSTRAINT inject_failure CHECK (tool <> 'compare_ledgers' OR batch_id <> '"+id+"')");
        try {
            worker.tick();
            var partial=ledger.detail(id);
            assertThat(partial.entries()).isEmpty();
            assertThat(partial.run()).extracting(Run::stage,Run::failures).containsExactly("QUEUED",1);
        } finally {db.execute("ALTER TABLE audit DROP CONSTRAINT inject_failure");}
        complete(id);
        assertThat(ledger.detail(id).trace()).extracting(Event::tool).containsOnlyOnce("tool_failure","compare_ledgers");
    }
    @Test void stopsRetryingAfterThirdFailure() {
        String id=create(sample());ledger.enqueue(id);
        db.execute("ALTER TABLE audit ADD CONSTRAINT stop_failure CHECK (tool <> 'compare_ledgers' OR batch_id <> '"+id+"')");
        try {for(int i=0;i<4;i++)worker.tick();}
        finally {db.execute("ALTER TABLE audit DROP CONSTRAINT stop_failure");}
        var result=ledger.detail(id);
        assertThat(result.run().stage()).isEqualTo("FAILED");
        assertThat(result.run().failures()).isEqualTo(3);
        assertThat(result.entries()).isEmpty();
    }
}

