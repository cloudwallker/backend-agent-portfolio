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
        schema.execute(old);
        schema.execute(old);
        var oldLedger=new Ledger(oldDb,null,null);
        assertThat(oldLedger.detail("b").entries().get(0)).extracting(Entry::decision,Entry::reviewedBy,Entry::reviewIdentity)
            .containsExactly("APPROVE",null,"UNKNOWN");
        assertThatThrownBy(()->oldLedger.decide(issue,new Decision("APPROVE","历史审批"),ReviewAccess.DEMO))
            .isInstanceOfSatisfying(org.springframework.web.server.ResponseStatusException.class,
                e->assertThat(e.getStatusCode().value()).isEqualTo(409));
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

