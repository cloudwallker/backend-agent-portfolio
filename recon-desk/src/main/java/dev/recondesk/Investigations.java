package dev.recondesk;

import dev.recondesk.Models.Closure;
import dev.recondesk.Models.Investigation;
import dev.recondesk.Models.Reviewer;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.time.OffsetDateTime;
import java.time.ZoneOffset;
import java.util.List;
import java.util.regex.Pattern;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Isolation;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

@Service
public class Investigations {
    private static final Pattern EVIDENCE=Pattern.compile("[\\p{L}\\p{N}][\\p{L}\\p{N}._:/-]{0,95}");
    private static final String READ = """
        SELECT i.id,c.assignee,c.claimed_at,c.evidence_ref,c.close_note,c.closed_at
        FROM issues i LEFT JOIN investigations c ON c.issue_id=i.id WHERE i.decision='ESCALATE'
        """;
    private final JdbcTemplate db;
    private final Ledger ledger;

    Investigations(JdbcTemplate db, Ledger ledger) {
        this.db=db;
        this.ledger=ledger;
    }

    private static OffsetDateTime time(ResultSet rs,int column) throws SQLException {
        var stamp=rs.getTimestamp(column);
        return stamp==null ? null : stamp.toInstant().atOffset(ZoneOffset.UTC);
    }

    private static Investigation row(ResultSet rs,int index) throws SQLException {
        String owner=rs.getString(2);
        OffsetDateTime closed=time(rs,6);
        String state=owner==null ? "WAITING" : closed==null ? "CLAIMED" : "CLOSED";
        return new Investigation(rs.getString(1),state,owner,time(rs,3),rs.getString(4),rs.getString(5),closed);
    }

    static List<Investigation> forBatch(JdbcTemplate db,String id) {
        return db.query(READ+" AND i.batch_id=? ORDER BY i.order_ref",Investigations::row,id);
    }

    private record Case(String batch,String order,String decision) {}
    private Case issue(String id,boolean lock) {
        var records=db.query("SELECT batch_id,order_ref,decision FROM issues WHERE id=?"+(lock ? " FOR UPDATE" : ""),
            (rs,index)->new Case(rs.getString(1),rs.getString(2),rs.getString(3)),id);
        if (records.isEmpty()) throw Ledger.missing();
        Case item=records.get(0);
        if (!"ESCALATE".equals(item.decision())) throw Ledger.conflict("请先将差异转交调查");
        return item;
    }

    private Investigation read(String id) {
        return db.queryForObject(READ+" AND i.id=?",Investigations::row,id);
    }

    private static void named(Reviewer actor) {
        if (!"TOKEN".equals(actor.mode()) || !actor.canApprove())
            throw new ResponseStatusException(HttpStatus.FORBIDDEN,"调查受理和结案需要个人审批身份");
    }

    @Transactional(isolation=Isolation.REPEATABLE_READ,readOnly=true)
    public Investigation view(String id) {
        issue(id,false);
        return read(id);
    }

    @Transactional(isolation=Isolation.READ_COMMITTED)
    public Investigation claim(String id,Reviewer actor) {
        named(actor);
        Case item=issue(id,true);
        Investigation current=read(id);
        if (current.assignee()!=null) {
            if (current.assignee().equals(actor.reviewer())) return current;
            throw Ledger.conflict("该调查已有经办人");
        }
        db.update("INSERT INTO investigations(issue_id,assignee) VALUES(?,?)",id,actor.reviewer());
        ledger.log(item.batch(),"investigation_claim",item.order()+" · "+actor.reviewer()+" 已接单");
        return read(id);
    }

    @Transactional(isolation=Isolation.READ_COMMITTED)
    public Investigation close(String id,Reviewer actor,Closure input) {
        named(actor);
        Case item=issue(id,true);
        Investigation current=read(id);
        if (current.assignee()==null) throw Ledger.conflict("调查尚未受理，请先接单");
        if (!current.assignee().equals(actor.reviewer()))
            throw new ResponseStatusException(HttpStatus.FORBIDDEN,"仅调查经办人可提交结案");
        if (input==null || input.evidenceRef()==null || !EVIDENCE.matcher(input.evidenceRef().strip()).matches())
            throw Ledger.bad("凭证号需以文字或数字开头，可含 ._:/-，最长 96 字");
        if (input.note()==null || input.note().isBlank() || input.note().length()>500)
            throw Ledger.bad("请填写 1 至 500 字结案意见");
        String evidence=input.evidenceRef().strip(), note=input.note().strip();
        if ("CLOSED".equals(current.state())) {
            if (evidence.equals(current.evidenceRef()) && note.equals(current.note())) return current;
            throw Ledger.conflict("已结案，凭证及意见不可改写");
        }
        db.update("UPDATE investigations SET evidence_ref=?,close_note=?,closed_at=CURRENT_TIMESTAMP WHERE issue_id=?",
            evidence,note,id);
        ledger.log(item.batch(),"investigation_close",item.order()+" · "+actor.reviewer()+" 已结案 · 凭证 "+evidence);
        return read(id);
    }
}

