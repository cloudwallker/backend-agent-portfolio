package dev.recondesk;

import dev.recondesk.Models.*;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.List;
import java.util.UUID;
import java.util.concurrent.Callable;
import java.util.concurrent.CyclicBarrier;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.TestExecutionListeners;
import org.springframework.test.context.support.DependencyInjectionTestExecutionListener;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;
import org.springframework.web.server.ResponseStatusException;
import static org.assertj.core.api.Assertions.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

@SpringBootTest(properties={"spring.datasource.url=${INVESTIGATION_TEST_JDBC:jdbc:h2:mem:investigation;DB_CLOSE_DELAY=-1}",
    "recon.worker=false","recon.sample=false"})
@TestExecutionListeners(DependencyInjectionTestExecutionListener.class)
class InvestigationTest {
    static final String TOKEN=UUID.randomUUID().toString(), SECOND=UUID.randomUUID().toString();
    static final Reviewer INTAKE=new Reviewer("TOKEN","交班岗",true), OWNER=new Reviewer("TOKEN","日班经办",true);
    @DynamicPropertySource static void configure(DynamicPropertyRegistry props) {
        props.add("RECON_REVIEWERS_JSON",()->"{\"日班经办\":\""+TOKEN+"\",\"交班岗\":\""+SECOND+"\"}");
    }
    @Autowired Ledger ledger;
    @Autowired Investigations cases;
    @Autowired ReconciliationWorker worker;
    @Autowired JdbcTemplate db;
    @Autowired WebApplicationContext context;
    MockMvc http;
    @BeforeEach void connect() {http=MockMvcBuilders.webAppContextSetup(context).build();}

    Detail sample(boolean escalate) {
        String id=ledger.create(UUID.randomUUID().toString(),new Import("拆分收款核查",
            List.of(new Order("SO-551",600L)),List.of(new Payment("A","SO-551",200L),new Payment("B","SO-551",400L)))).id();
        ledger.enqueue(id);
        for (int i=0;i<3;i++) worker.tick();
        String issue=ledger.detail(id).entries().get(0).issueId();
        if (escalate) ledger.decide(issue,new Decision("ESCALATE","需渠道补齐拆单凭证"),INTAKE);
        return ledger.detail(id);
    }

    @Test void oldEscalationStartsWaitingAndTerminalDecisionStaysImmutable() {
        var before=sample(true);
        String issue=before.entries().get(0).issueId(), batch=before.batch().id();
        assertThat(before.followupCount()).isEqualTo(1);
        assertThat(before.investigations()).singleElement().extracting(Investigation::state,Investigation::assignee)
            .containsExactly("WAITING",null);
        assertThat(db.queryForObject("SELECT COUNT(*) FROM investigations WHERE issue_id=?",Integer.class,issue)).isZero();
        assertThatThrownBy(()->cases.claim(issue,ReviewAccess.DEMO)).isInstanceOfSatisfying(ResponseStatusException.class,
            e->assertThat(e.getStatusCode().value()).isEqualTo(403));
        var claim=cases.claim(issue,OWNER);
        assertThat(claim.claimedAt()).isNotNull();
        assertThat(ledger.detail(batch).followupCount()).isEqualTo(1);
        var resolution=new Closure("CASE-77","=说明,\"拆分\"\n凭证已核对");
        var result=cases.close(issue,OWNER,resolution);
        assertThat(cases.close(issue,OWNER,resolution)).isEqualTo(result);
        assertThat(cases.claim(issue,OWNER)).isEqualTo(result);
        var after=ledger.detail(batch);
        assertThat(after.entries()).isEqualTo(before.entries());
        assertThat(after.followupCount()).isZero();
        assertThat(after.trace()).extracting(Event::tool).endsWith("human_decision","investigation_claim","investigation_close");
        assertThat(after.investigations()).containsExactly(result);
        String csv=new String(ledger.handoff(batch,true),StandardCharsets.UTF_8);
        assertThat(csv).contains("调查已结案","交班岗","需渠道补齐拆单凭证","日班经办","CASE-77","\"'=说明,\"\"拆分\"\"\n凭证已核对\"");
        String standard=new String(ledger.handoff(batch),StandardCharsets.UTF_8);
        assertThat(standard.lines().findFirst().orElseThrow().split(",")).hasSize(13);
        assertThat(standard).contains("调查已结案","需渠道补齐拆单凭证").doesNotContain("CASE-77");
        ledger.decide(issue,new Decision("ESCALATE","需渠道补齐拆单凭证"),INTAKE);
        assertThat(ledger.detail(batch).trace()).hasSize(after.trace().size());
    }

    @Test void personalIdentityAndStateGuardEveryTransition() throws Exception {
        var d=sample(false);String id=d.entries().get(0).issueId(), p="/api/issues/"+id+"/investigation";
        String closure="{\"evidenceRef\":\"CASE-123\",\"note\":\"渠道已回函\"}";
        http.perform(get(p)).andExpect(status().isConflict());
        http.perform(get("/api/issues/absent/investigation")).andExpect(status().isNotFound());
        http.perform(post(p+"/claim").contentType("application/json").content("{}")).andExpect(status().isUnauthorized());
        http.perform(post(p+"/claim").header("Authorization","Bearer "+TOKEN)).andExpect(status().isConflict());
        ledger.decide(id,new Decision("ESCALATE","核实交易原因"),INTAKE);
        http.perform(post(p+"/claim").header("Authorization","Bearer "+TOKEN).contentType("application/json")
            .content("{\"assignee\":\"spoofed\"}")).andExpect(status().isBadRequest());
        http.perform(post(p+"/close").header("Authorization","Bearer "+TOKEN).contentType("application/json").content(closure))
            .andExpect(status().isConflict());
        http.perform(post(p+"/claim").header("Authorization","Bearer "+TOKEN).contentType("application/json").content("{}"))
            .andExpect(status().isOk()).andExpect(jsonPath("$.assignee").value(OWNER.reviewer()));
        http.perform(post(p+"/close").header("Authorization","Bearer "+SECOND).contentType("application/json").content(closure))
            .andExpect(status().isForbidden());
        for (String invalid:List.of("{\"evidenceRef\":\"/path\",\"note\":\"核实\"}","{\"evidenceRef\":\"C\",\"note\":\" \"}"))
            http.perform(post(p+"/close").header("Authorization","Bearer "+TOKEN).contentType("application/json").content(invalid))
                .andExpect(status().isBadRequest());
        http.perform(post(p+"/close").header("Authorization","Bearer "+TOKEN).contentType("application/json").content(closure))
            .andExpect(status().isOk()).andExpect(jsonPath("$.state").value("CLOSED"));
        http.perform(post(p+"/close").header("Authorization","Bearer "+TOKEN).contentType("application/json")
            .content(closure.replace("CASE-123","CASE-124"))).andExpect(status().isConflict());
        http.perform(get(p)).andExpect(jsonPath("$.evidenceRef").value("CASE-123"));
    }

    @Test void eightCompetingHandlersAndEightClosingRetriesPersistOneEventEach() throws Exception {
        var before=sample(true);
        String id=before.entries().get(0).issueId();
        var pool=Executors.newFixedThreadPool(8);
        try {
            var gate=new CyclicBarrier(8);
            List<Callable<String>> contenders=new ArrayList<>();
            for(int i=0;i<8;i++) {
                var actor=new Reviewer("TOKEN","经办"+i,true);
                contenders.add(()->{
                    gate.await(10,TimeUnit.SECONDS);
                    try {return cases.claim(id,actor).assignee();}
                    catch(ResponseStatusException e) {assertThat(e.getStatusCode().value()).isEqualTo(409);return null;}
                });
            }
            var winners=new ArrayList<String>();
            for (var request:pool.invokeAll(contenders)) {
                String who=request.get(20,TimeUnit.SECONDS); if(who!=null) winners.add(who);
            }
            assertThat(winners).hasSize(1);
            var winner=new Reviewer("TOKEN",winners.get(0),true);
            var closes=new ArrayList<Callable<Investigation>>();
            for(int i=0;i<8;i++) closes.add(()->{
                gate.await(10,TimeUnit.SECONDS);
                return cases.close(id,winner,new Closure("DOC-1","渠道回复已复核"));
            });
            var receipts=pool.invokeAll(closes);
            var committed=cases.view(id);
            for(var receipt:receipts) assertThat(receipt.get(20,TimeUnit.SECONDS)).isEqualTo(committed);
            assertThat(committed.state()).isEqualTo("CLOSED");
            var after=ledger.detail(before.batch().id());
            assertThat(after.trace()).filteredOn(e->e.tool().equals("investigation_claim")).hasSize(1);
            assertThat(after.trace()).filteredOn(e->e.tool().equals("investigation_close")).hasSize(1);
        } finally {pool.shutdownNow();}
    }
}

