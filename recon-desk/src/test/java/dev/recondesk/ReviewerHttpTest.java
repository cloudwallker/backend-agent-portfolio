package dev.recondesk;

import dev.recondesk.Models.*;
import java.util.List;
import java.util.UUID;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.core.io.ClassPathResource;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.init.ResourceDatabasePopulator;
import org.springframework.mock.env.MockEnvironment;
import org.springframework.test.context.DynamicPropertyRegistry;
import org.springframework.test.context.DynamicPropertySource;
import org.springframework.test.context.TestExecutionListeners;
import org.springframework.test.context.support.DependencyInjectionTestExecutionListener;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.context.WebApplicationContext;
import static org.assertj.core.api.Assertions.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.*;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

@SpringBootTest(properties={"spring.datasource.url=jdbc:h2:mem:review-http;DB_CLOSE_DELAY=-1","recon.worker=false","recon.sample=false"})
@TestExecutionListeners(DependencyInjectionTestExecutionListener.class)
class ReviewerHttpTest {
    private static final String ALICE = UUID.randomUUID().toString();
    private static final String BOB = UUID.randomUUID().toString();
    private static final String BODY = "{\"action\":\"APPROVE\",\"note\":\"已核对收据\"}";
    @DynamicPropertySource
    static void reviewers(DynamicPropertyRegistry props) {
        props.add("RECON_REVIEWERS_JSON",()->"{\"Alice\":\""+ALICE+"\",\"Bob\":\""+BOB+"\"}");
    }
    @Autowired WebApplicationContext application;
    @Autowired Ledger ledger;
    @Autowired JdbcTemplate db;
    @Autowired ReconciliationWorker worker;
    MockMvc http;
    @BeforeEach void connect() { http=MockMvcBuilders.webAppContextSetup(application).build(); }

    private Detail newCase() {
        String id=ledger.create(UUID.randomUUID().toString(),new Import("人工复核",List.of(new Order("a",100L)),List.of())).id();
        ledger.enqueue(id);
        for (int i=0;i<3;i++) worker.tick();
        return ledger.detail(id);
    }
    @Test void missingOrInvalidIdentityCannotApproveOrImpersonate() throws Exception {
        var item=newCase();
        String url="/api/issues/"+item.entries().get(0).issueId()+"/decision";
        http.perform(get("/api/reviewer")).andExpect(status().isOk()).andExpect(jsonPath("$.canApprove").value(false));
        http.perform(get("/api/reviewer").header("Authorization","Bearer "+UUID.randomUUID()))
            .andExpect(status().isUnauthorized());
        http.perform(post(url).contentType("application/json").content(BODY)).andExpect(status().isUnauthorized());
        http.perform(post(url).header("Authorization","Bearer "+UUID.randomUUID()).contentType("application/json").content(BODY))
            .andExpect(status().isUnauthorized());
        http.perform(post(url).header("Authorization","Bearer "+ALICE).contentType("application/json")
            .content("{\"action\":\"APPROVE\",\"note\":\"x\",\"reviewedBy\":\"Bob\"}")).andExpect(status().isBadRequest());
        assertThat(ledger.detail(item.batch().id()).entries().get(0).decision()).isEqualTo("OPEN");
    }
    @Test void onlySameIdentityMayReplayAndDecisionIsAttributed() throws Exception {
        var item=newCase();
        String url="/api/issues/"+item.entries().get(0).issueId()+"/decision";
        http.perform(get("/api/reviewer").header("Authorization","Bearer "+ALICE)).andExpect(jsonPath("$.reviewer").value("Alice"))
            .andExpect(header().string("Cache-Control","no-store"));
        for (int i=0;i<2;i++)
            http.perform(post(url).header("Authorization","Bearer "+ALICE).contentType("application/json").content(BODY))
                .andExpect(status().isNoContent());
        http.perform(post(url).header("Authorization","Bearer "+BOB).contentType("application/json").content(BODY))
            .andExpect(status().isConflict());
        var result=ledger.detail(item.batch().id());
        assertThat(result.entries().get(0)).extracting(Entry::reviewedBy,Entry::reviewIdentity).containsExactly("Alice","TOKEN");
        assertThat(result.trace()).filteredOn(ev->ev.tool().equals("human_decision")).singleElement()
            .satisfies(ev->assertThat(ev.detail()).contains("Alice").doesNotContain(ALICE,BOB));
    }
    @Test void additiveUpgradePreservesLegacyDecisionWithoutInventingReviewer() throws Exception {
        var item=newCase();
        String issue=item.entries().get(0).issueId();
        // Recreate the old table layout on an isolated H2 database, without the attribution table.
        var old=new org.springframework.jdbc.datasource.DriverManagerDataSource("jdbc:h2:mem:"+UUID.randomUUID()+";DB_CLOSE_DELAY=-1","sa","");
        var schema=new ResourceDatabasePopulator(new ClassPathResource("schema.sql"));
        schema.execute(old);
        var oldDb=new JdbcTemplate(old);
        oldDb.execute("DROP TABLE issue_reviewers");
        oldDb.update("INSERT INTO batches(id,batch_name,request_key,payload_hash) VALUES('b','旧批次','key','hash')");
        oldDb.update("INSERT INTO entries VALUES('b','a',100,0,0,'MISSING')");
        oldDb.update("INSERT INTO issues(id,batch_id,order_ref,decision,note) VALUES(?,'b','a','APPROVE','历史审批')",issue);
        oldDb.update("INSERT INTO runs(id,batch_id,stage) VALUES('r','b','DONE')");
        schema.execute(old);
        schema.execute(old);
        var oldLedger=new Ledger(oldDb,null,null);
        assertThat(oldLedger.detail("b").entries().get(0)).extracting(Entry::decision,Entry::reviewedBy,Entry::reviewIdentity)
            .containsExactly("APPROVE",null,"UNKNOWN");
        assertThat(new String(oldLedger.handoff("b"),java.nio.charset.StandardCharsets.UTF_8))
            .contains("\"历史身份未知\",,,\"历史审批\"");
        assertThatThrownBy(()->oldLedger.decide(issue,new Decision("APPROVE","历史审批"),ReviewAccess.DEMO))
            .isInstanceOfSatisfying(org.springframework.web.server.ResponseStatusException.class,
                e->assertThat(e.getStatusCode().value()).isEqualTo(409));
    }
    @Test void handoffRequiresCompletedBatchAndExportsHeaderForBalancedReceipts() throws Exception {
        String id=ledger.create(UUID.randomUUID().toString(),new Import("平账",List.of(new Order("one",100L)),
            List.of(new Payment("bank","one",100L)))).id();
        String path="/api/batches/"+id+"/handoff.csv";
        http.perform(get("/api/batches/missing/handoff.csv")).andExpect(status().isNotFound());
        http.perform(get(path)).andExpect(status().isConflict());
        ledger.enqueue(id);
        worker.tick();
        http.perform(get(path)).andExpect(status().isConflict());
        worker.tick();
        byte[] body=http.perform(get(path)).andExpect(status().isOk()).andExpect(header().string("Cache-Control","no-store"))
            .andExpect(header().string("Content-Disposition","attachment; filename=\"recon-handoff-"+id+".csv\""))
            .andReturn().getResponse().getContentAsByteArray();
        String csv=new String(body,java.nio.charset.StandardCharsets.UTF_8);
        assertThat(csv).startsWith("\uFEFF批次编号,批次名称").endsWith("处理意见\r\n");
        assertThat(csv.lines().count()).isEqualTo(1);
    }

    @Test void handoffPreservesSignedAmountsAndEscapesFormulaQuotesAndLineBreaks() throws Exception {
        String id=ledger.create(UUID.randomUUID().toString(),new Import("=示例,门店",
            List.of(new Order("-009",560L),new Order("A",120L)),List.of(new Payment("bank","-009",500L)))).id();
        ledger.enqueue(id);
        for (int step=0;step<3;step++) worker.tick();
        String issue=ledger.detail(id).entries().stream().filter(e->e.orderRef().equals("-009")).findFirst().orElseThrow().issueId();
        String note="＠备注,\"待查\"\n请核实";
        ledger.decide(issue,new Decision("ESCALATE",note),new Reviewer("TOKEN","Alice",true));
        String csv=new String(http.perform(get("/api/batches/"+id+"/handoff.csv")).andExpect(status().isOk())
            .andReturn().getResponse().getContentAsByteArray(),java.nio.charset.StandardCharsets.UTF_8);
        assertThat(csv).contains("\"'=示例,门店\"","\"'-009\",\"金额不符\",560,500,-60,1,\"已转交\",\"个人令牌\",\"Alice\"",
            "\"'＠备注,\"\"待查\"\"\n请核实\"").doesNotContain(ALICE);
        assertThat(csv.indexOf("\"A\",\"缺少流水\"")).isPositive().isLessThan(csv.indexOf("\"'-009\""));
        assertThat(csv).contains(ledger.detail(id).entries().stream().filter(e->e.issueId().equals(issue))
            .findFirst().orElseThrow().decidedAt().toInstant().toString());
    }

    @Test void legacySharedReceiptKeepsOriginalEvidenceAndOnlyTheSharedSeatCanReplay() {
        var item=newCase();
        String batch=item.batch().id(), issue=item.entries().get(0).issueId();
        String oldName=ReviewAccess.LEGACY_DESK_NAME;
        String note="意见中保留原署名："+oldName;
        ledger.decide(issue,new Decision("APPROVE",note),new Reviewer("DEMO",oldName,true));
        assertThat(ledger.detail(batch).entries().get(0).reviewedBy()).isEqualTo(ReviewAccess.DEMO.reviewer());
        assertThat(ledger.detail(batch).trace()).last()
            .satisfies(ev->assertThat(ev.detail()).isEqualTo("a · APPROVE · 共享复核席 · "+note));
        assertThat(db.queryForObject("SELECT reviewer_name FROM issue_reviewers WHERE issue_id=?",String.class,issue))
            .isEqualTo(oldName);
        ledger.decide(issue,new Decision("APPROVE",note),ReviewAccess.DEMO);
        assertThatThrownBy(()->ledger.decide(issue,new Decision("APPROVE",note),new Reviewer("TOKEN","共享复核席",true)))
            .isInstanceOfSatisfying(org.springframework.web.server.ResponseStatusException.class,
                e->assertThat(e.getStatusCode().value()).isEqualTo(409));
        assertThat(db.queryForObject("SELECT COUNT(*) FROM audit WHERE batch_id=? AND tool='human_decision'",Integer.class,batch))
            .isEqualTo(1);
        assertThat(new String(ledger.handoff(batch),java.nio.charset.StandardCharsets.UTF_8))
            .contains("\"共享席位\",\"共享复核席\"").contains(note);
    }

    @Test void malformedOrAmbiguousConfigurationStopsStartupWithoutPrintingSecrets() {
        List<String> invalid=List.of("", "{}", ALICE, "{\"x\":\""+ALICE+"\",\"x\":\""+BOB+"\"}",
            "{\"x\":\""+ALICE+"\",\"y\":\""+ALICE+"\"}");
        for (String config:invalid) {
            assertThatThrownBy(()->new ReviewAccess(new MockEnvironment().withProperty("RECON_REVIEWERS_JSON",config)))
                .isInstanceOf(IllegalArgumentException.class).hasNoCause().hasMessageNotContaining(ALICE);
        }
        assertThat(new ReviewAccess(new MockEnvironment()).identify(null)).isEqualTo(ReviewAccess.DEMO);
    }
}

