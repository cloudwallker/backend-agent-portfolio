package dev.recondesk;

import dev.recondesk.Models.Reviewer;
import java.util.List;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

@Service
public class WatchHandoffs {
    public record Request(Integer expectedRevision, String toOwner, String reason) {}
    public record Entry(int revision, String fromOwner, String toOwner, String reason, String transferredAt) {}
    public record State(String currentOwner, int revision, List<Entry> history) {}
    private final JdbcTemplate db;
    private final ReviewAccess access;
    private final Ledger ledger;

    WatchHandoffs(JdbcTemplate db, ReviewAccess access, Ledger ledger) {
        this.db = db;
        this.access = access;
        this.ledger = ledger;
    }

    @Transactional(isolation=Isolation.REPEATABLE_READ, readOnly=true)
    public State state(String id) {
        String opener = db.queryForList("SELECT owner_name FROM channel_receipt_watches WHERE statement_id=?",
            String.class,id).stream().findFirst().orElseThrow(Ledger::missing);
        List<Entry> history = db.query("""
            SELECT revision,from_owner,to_owner,reason,transferred_at FROM channel_watch_handoffs
            WHERE statement_id=? ORDER BY revision
            """, (rs,i) -> new Entry(rs.getInt(1),rs.getString(2),rs.getString(3),rs.getString(4),
                rs.getTimestamp(5).toInstant().toString()),id);
        if (history.isEmpty()) return new State(opener,0,history);
        Entry latest = history.get(history.size()-1);
        return new State(latest.toOwner(),latest.revision(),history);
    }

    @Transactional(isolation=Isolation.READ_COMMITTED)
    public Entry transfer(String id, Request input, Reviewer actor) {
        ReceiptWatches.requirePersonal(actor);
        if (input==null || input.expectedRevision()==null || input.expectedRevision()<0 || input.toOwner()==null)
            throw Ledger.bad("请选择接班人并提供当前交接版本");
        String reason = ReceiptWatches.note(input.reason());
        var scope = db.query("SELECT merchant,channel,batch_id,statement_ref FROM channel_statements WHERE id=?",
            (rs,i)->List.of(rs.getString(1),rs.getString(2),rs.getString(3),rs.getString(4)),id)
            .stream().findFirst().orElseThrow(Ledger::missing);
        Settlements.lockScope(db,scope.get(0),scope.get(1));
        State saved = state(id);
        if (input.expectedRevision()<saved.revision()) {
            Entry prior = saved.history().get(input.expectedRevision());
            if (prior.fromOwner().equals(actor.reviewer()) && prior.toOwner().equals(input.toOwner()) && prior.reason().equals(reason))
                return prior;
            throw Ledger.conflict("这次交接已由其他操作完成，请刷新查看现负责人");
        }
        if (input.expectedRevision()!=saved.revision()) throw Ledger.conflict("交接版本不符，请刷新");
        if (db.queryForObject("SELECT COUNT(*) FROM channel_confirmations WHERE statement_id=?",Integer.class,id)>0)
            throw Ledger.conflict("该结算单已核销，不能再转交跟催");
        if (!saved.currentOwner().equals(actor.reviewer()))
            throw new ResponseStatusException(HttpStatus.FORBIDDEN,"只有当前负责人可以转交跟催");
        if (actor.reviewer().equals(input.toOwner()) || !access.reviewerNames().contains(input.toOwner()))
            throw Ledger.bad("请选择另一位已配置个人身份的复核员");
        int next = saved.revision()+1;
        db.update("INSERT INTO channel_watch_handoffs(statement_id,revision,from_owner,to_owner,reason) VALUES(?,?,?,?,?)",
            id,next,actor.reviewer(),input.toOwner(),reason);
        ledger.log(scope.get(2),"receipt_handoff",scope.get(3)+" · "+actor.reviewer()+" → "+input.toOwner());
        return state(id).history().get(next-1);
    }
}
