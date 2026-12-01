package dev.recondesk;

import dev.recondesk.Models.*;
import dev.recondesk.Settlements.*;
import java.util.*;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.test.context.TestExecutionListeners;
import org.springframework.test.context.support.DependencyInjectionTestExecutionListener;
import org.springframework.web.server.ResponseStatusException;
import static org.assertj.core.api.Assertions.*;

@SpringBootTest(properties={"spring.datasource.url=jdbc:h2:mem:channel;DB_CLOSE_DELAY=-1","recon.worker=false","recon.sample=false"})
@TestExecutionListeners(DependencyInjectionTestExecutionListener.class)
class SettlementTest {
    @Autowired Ledger ledger;
    @Autowired Settlements settlements;
    @Autowired ReceiptWatches watches;
    @Autowired ReceiptCandidates receiptCandidates;
    @Autowired ReconciliationWorker worker;
    @Autowired CrossDay crossDay;
    @Test void candidateLimitDoesNotHideAConflictOrReserveEvidence() {
        String merchant=newId();
        String orig=batch(merchant,DAY,ORDERS,List.of());
        String id=settlements.upload(upload(orig,orig,"ST-SEARCH",LINES)).id();
        assertThat(receiptCandidates.search(id,1).status()).isEqualTo("NO_WATCH");
        var original=watches.open(id,new ReceiptWatches.Open(java.time.LocalDate.parse(NEXT),"等待回单"),PERSON);
        var bank=new Payment("BN-1","PAYOUT",49000L);
        String paid=batch(merchant,NEXT,List.of(),List.of(bank));
        var found=receiptCandidates.search(id,1);
        assertThat(found.candidates()).singleElement().extracting(ReceiptCandidates.Batch::batchId).isEqualTo(paid);
        assertThat(watches.detail(id)).isEqualTo(original);
        batch(merchant,"2026-07-02",List.of(),List.of(new Payment("BN-1","OTHER",48999L)));
        var ambiguous=receiptCandidates.search(id,1);
        assertThat(ambiguous.status()).isEqualTo("AMBIGUOUS");
        assertThat(ambiguous.totalReceipts()).isEqualTo(2);
        assertThat(ambiguous.ambiguousReceipts()).hasSize(1);
        assertThat(ambiguous.truncated()).isTrue();
        assertThat(ambiguous.candidates()).isEmpty();
        status(409,()->watches.attach(id,new ReceiptWatches.LinkInput(paid,"查询后复核"),PERSON));
    }

    @Test void laterDuplicatePreventsConfirmationOfAnAlreadyLocatedReceipt() {
        String merchant=newId();
        String orig=batch(merchant,DAY,ORDERS,List.of());
        var upload=upload(orig,orig,"ST-LATE",LINES);
        var first=settlements.upload(upload);
        var start=new ReceiptWatches.Open(java.time.LocalDate.parse(NEXT),"银行次日发回单");
        watches.open(first.id(),start,PERSON);
        var bank=new Payment("BN-1","PAYOUT",49000L);
        String received=batch(merchant,NEXT,List.of(),List.of(bank));
        var attachment=new ReceiptWatches.LinkInput(received,"已核对银行对账文件");
        var linked=watches.attach(first.id(),attachment,PERSON);
        assertThat(settlements.upload(upload).status()).isEqualTo("READY");
        batch(merchant,"2026-07-02",List.of(),List.of(bank));
        assertThat(settlements.get(first.id()).problems()).contains("BANK_AMBIGUOUS");
        status(409,()->settlements.confirm(first.id(),WHY,PERSON));
        assertThat(watches.attach(first.id(),attachment,PERSON)).isEqualTo(linked);
        assertThat(watches.due(orig,java.time.LocalDate.parse(NEXT))).singleElement()
                .extracting(ReceiptWatches.Row::receiptAttached).isEqualTo(true);
    }
    private static final Reviewer PERSON=new Reviewer("TOKEN","清算甲",true);
    private static final Approval WHY=new Approval("结算单与银行流水逐笔核对");
    private static final String DAY="2026-06-30", NEXT="2026-07-01";
    private static final List<Order> ORDERS=List.of(new Order("S1",35800L),new Order("S2",14200L));
    private static final List<Line> LINES=List.of(new Line("S1",35800L,800L,"F-A"),new Line("S2",14200L,200L,"F-B"));
    private String newId(){return UUID.randomUUID().toString();}
    private String batch(String scope,String day,List<Order> orders,List<Payment> payments) {
        String id=ledger.create(newId(),new Import(day,orders,payments,scope,"CH",day)).id();
        ledger.enqueue(id);
        for(int i=0;i<10 && !"DONE".equals(ledger.detail(id).run().stage());i++) worker.tick();
        assertThat(ledger.detail(id).run().stage()).isEqualTo("DONE");return id;
    }
    private Upload upload(String batch,String bank,String number,List<Line> lines) {
        return new Upload(batch,number,bank,"BN-1",lines);
    }
    private static void status(int http,org.assertj.core.api.ThrowableAssert.ThrowingCallable call) {
        assertThatThrownBy(call).isInstanceOfSatisfying(ResponseStatusException.class,e->assertThat(e.getStatusCode().value()).isEqualTo(http));
    }
    @Test void statementUsesRealReceiptsWithoutChangingTheDailySnapshot() {
        String scope=newId();
        String orders=batch(scope,DAY,ORDERS,List.of());
        String bank=batch(scope,NEXT,List.of(),List.of(new Payment("BN-1","PAYOUT",49000L)));
        var before=ledger.detail(orders);
        var form=upload(orders,bank,"ST-1",LINES);
        var preview=settlements.upload(form);
        assertThat(preview.status()).isEqualTo("READY");
        assertThat(List.of(preview.grossCents(),preview.feeCents(),preview.netCents(),preview.bankCents(),preview.deltaCents()))
            .containsExactly(50000L,1000L,49000L,49000L,0L);
        assertThat(settlements.upload(upload(orders,bank,"ST-1",List.of(LINES.get(1),LINES.get(0)))).id()).isEqualTo(preview.id());
        status(409,()->settlements.upload(upload(orders,bank,"ST-1",List.of(LINES.get(0)))));
        status(403,()->settlements.confirm(preview.id(),WHY,ReviewAccess.DEMO));
        var conflict=settlements.upload(upload(orders,bank,"ST-2",LINES));
        var confirmed=settlements.confirm(preview.id(),WHY,PERSON);
        assertThat(confirmed.confirmedBy()).isEqualTo(PERSON.reviewer());
        assertThat(settlements.confirm(preview.id(),WHY,PERSON)).isEqualTo(confirmed);
        assertThat(settlements.get(conflict.id()).problems()).contains("SETTLEMENT_ALREADY_USED");
        var after=ledger.detail(orders);
        assertThat(after.entries()).isEqualTo(before.entries());
        assertThat(after.followupCount()).isZero();
        assertThat(ledger.detail(bank).followupCount()).isZero();
        assertThat(after.settlementUses()).hasSize(2);
        assertThat(ledger.detail(bank).settlementUses()).hasSize(1);
        status(409,()->ledger.decide(after.entries().get(0).issueId(),new Decision("APPROVE","手工处理"),PERSON));
        assertThat(new String(ledger.handoff(orders),java.nio.charset.StandardCharsets.UTF_8)).contains("ST-1","渠道已核销","BN-1");
    }
    @Test void reportShortByOneCentMissingFeeEvidenceAndRealGrossMismatch() {
        String scope=newId();
        String orders=batch(scope,DAY,ORDERS,List.of());
        String bank=batch(scope,NEXT,List.of(),List.of(new Payment("BN-1","PAYOUT",48999L)));
        var v=settlements.upload(upload(orders,bank,"ST-1",LINES));
        assertThat(v.deltaCents()).isEqualTo(-1);assertThat(v.problems()).containsExactly("NET_MISMATCH");
        var l=new Line("S1",35799L,800L,null);
        var wrong=settlements.upload(upload(orders,bank,"ST-2",List.of(l,LINES.get(1))));
        assertThat(wrong.deltaCents()).isZero();
        assertThat(wrong.problems()).containsExactlyInAnyOrder("ORDER_GROSS_MISMATCH","FEE_EVIDENCE_MISSING");
        status(409,()->settlements.confirm(wrong.id(),WHY,PERSON));
        var other=batch(newId(),NEXT,List.of(),List.of(new Payment("BN-1","PAYOUT",49000L)));
        status(409,()->settlements.upload(upload(orders,other,"ST-3",LINES)));
        status(400,()->settlements.upload(upload(orders,bank,"ST-3",List.of(new Line("S1",90L,100L,"F")))));
        status(400,()->settlements.upload(upload(orders,bank,"ST-3",List.of(l,l))));
        String early=batch(scope,"2026-06-29",List.of(),List.of(new Payment("OTHER","PAYOUT",49000L)));
        assertThat(settlements.upload(new Upload(orders,"ST-E",early,"OTHER",LINES)).problems()).contains("BANK_DATE_BEFORE_ORDER");
    }
    @Test void previousDispositionAndDuplicateBankVoucherBlockAnotherUse() {
        String scope=newId();
        String orders=batch(scope,DAY,ORDERS,List.of());
        String bank=batch(scope,NEXT,List.of(),List.of(new Payment("BN-1","PAYOUT",49000L)));
        var preview=settlements.upload(upload(orders,bank,"ST-1",LINES));
        ledger.decide(ledger.detail(orders).entries().get(0).issueId(),new Decision("ESCALATE","已转交"),PERSON);
        batch(scope,NEXT,List.of(),List.of(new Payment("BN-1","SECOND",49000L)));
        assertThat(settlements.get(preview.id()).problems()).containsExactlyInAnyOrder("ISSUE_ALREADY_REVIEWED","BANK_AMBIGUOUS");
        status(409,()->settlements.confirm(preview.id(),WHY,PERSON));
    }
    @Test void crossDayAndChannelCanNeverConsumeTheSameVoucherInEitherOrder() {
        for(boolean channelFirst:List.of(true,false)) {
            String scope=newId();
            String order=batch(scope,DAY,List.of(new Order("A",49000L)),List.of());
            String bank=batch(scope,NEXT,List.of(),List.of(new Payment("BN-1","A",49000L)));
            var pair=crossDay.view(order).candidates().get(0);
            var req=new Confirmation(pair.orderIssueId(),pair.paymentIssueId(),"双方证据一致");
            var v=settlements.upload(upload(order,bank,"ST",List.of(new Line("A",49000L,0L,null))));
            if(channelFirst) {
                settlements.confirm(v.id(),WHY,PERSON);
                assertThat(crossDay.view(order).candidates()).isEmpty();status(409,()->crossDay.confirm(req,PERSON));
            } else {
                crossDay.confirm(req,PERSON);
                assertThat(settlements.get(v.id()).problems()).containsExactly("CROSS_DAY_ALREADY_USED");
                status(409,()->settlements.confirm(v.id(),WHY,PERSON));
            }
        }
    }
}
