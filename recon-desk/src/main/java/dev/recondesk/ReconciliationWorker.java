package dev.recondesk;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;
import java.util.List;

@Service
public class ReconciliationWorker {
    private static final Logger LOG = LoggerFactory.getLogger(ReconciliationWorker.class);
    private final JdbcTemplate db;
    private final TransactionTemplate tx;
    private final Ledger ledger;
    record Task(String batch, String stage, int failures) {}

    ReconciliationWorker(JdbcTemplate db, TransactionTemplate tx, Ledger ledger) {
        this.db=db; this.tx=tx; this.ledger=ledger;
    }
    public boolean tick() {
        List<Task> pending = db.query("""
            SELECT batch_id,stage,failures FROM runs WHERE stage IN ('QUEUED','MATCHED','REVIEW')
            ORDER BY created_at,id LIMIT 1
            """,(r,i)->new Task(r.getString(1),r.getString(2),r.getInt(3)));
        if (pending.isEmpty()) return false;
        Task task = pending.get(0);
        try {
            tx.executeWithoutResult(s -> {
                if (!stillCurrent(task)) return;
                String next = switch (task.stage()) {
                    case "QUEUED" -> compare(task.batch());
                    case "MATCHED" -> route(task.batch());
                    case "REVIEW" -> openIssues(task.batch());
                    default -> throw new IllegalStateException("非法阶段");
                };
                db.update("UPDATE runs SET stage=?,failures=0 WHERE batch_id=?",next,task.batch());
            });
        } catch (RuntimeException e) {
            LOG.warn("核账批次 {} 在阶段 {} 失败",task.batch(),task.stage(),e);
            tx.executeWithoutResult(s -> {
                if (!stillCurrent(task)) return;
                boolean exhausted = task.failures() + 1 >= 3;
                db.update("UPDATE runs SET failures=failures+1, stage=? WHERE batch_id=?",
                    exhausted ? "FAILED" : task.stage(),task.batch());
                ledger.log(task.batch(),"tool_failure",task.stage() + (exhausted ? " · 已到重试上限，任务终止" : " · 本步回滚，等待重试"));
            });
        }
        return true;
    }
    private boolean stillCurrent(Task expected) {
        var locked = db.query("SELECT batch_id,stage,failures FROM runs WHERE batch_id=? FOR UPDATE",
            (r,i)->new Task(r.getString(1),r.getString(2),r.getInt(3)),expected.batch());
        return !locked.isEmpty() && expected.equals(locked.get(0));
    }

    private String compare(String id) {
        int count = db.update("""
            INSERT INTO entries(batch_id,order_ref,expected,received,receipts,kind)
            SELECT ?,k.order_ref,COALESCE(o.cents,0),COALESCE(p.received,0),COALESCE(p.receipts,0),
            CASE WHEN o.order_ref IS NULL THEN 'ORPHAN'
                 WHEN p.receipts IS NULL THEN 'MISSING'
                 WHEN p.receipts>1 THEN 'MULTIPLE'
                 WHEN o.cents<>p.received THEN 'AMOUNT' ELSE 'MATCH' END
            FROM (SELECT order_ref FROM order_lines WHERE batch_id=? UNION
                  SELECT order_ref FROM payment_lines WHERE batch_id=?) k
            LEFT JOIN order_lines o ON o.batch_id=? AND o.order_ref=k.order_ref
            LEFT JOIN (SELECT order_ref,COUNT(*) receipts,SUM(cents) received FROM payment_lines
                       WHERE batch_id=? GROUP BY order_ref) p ON p.order_ref=k.order_ref
            """,id,id,id,id,id);
        ledger.log(id,"compare_ledgers","已按订单号汇总并核验 " + count + " 组记录");
        return "MATCHED";
    }
    private String route(String id) {
        int issues = db.queryForObject("SELECT COUNT(*) FROM entries WHERE batch_id=? AND kind<>'MATCH'",Integer.class,id);
        ledger.log(id,"choose_route",issues==0 ? "全部匹配，直接结案" : "发现 " + issues + " 组差异，转入人工复核");
        return issues==0 ? "DONE" : "REVIEW";
    }
    private String openIssues(String id) {
        List<String> refs=db.queryForList("SELECT order_ref FROM entries WHERE batch_id=? AND kind<>'MATCH'",String.class,id);
        db.batchUpdate("INSERT INTO issues(id,batch_id,order_ref) VALUES(?,?,?)",refs,250,(ps,ref)->{
            ps.setString(1,Ledger.uuid()); ps.setString(2,id); ps.setString(3,ref);
        });
        ledger.log(id,"open_cases","已建立 " + refs.size() + " 张复核单，保留原始金额");
        return "DONE";
    }
}
@Component
@ConditionalOnProperty(name="recon.worker",matchIfMissing=true)
class Poller {
    private final ReconciliationWorker worker;
    Poller(ReconciliationWorker worker) { this.worker=worker; }
    @Scheduled(fixedDelayString="${recon.delay:300}")
    void poll() { worker.tick(); }
}

