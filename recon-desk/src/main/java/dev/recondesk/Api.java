package dev.recondesk;

import dev.recondesk.Models.*;
import org.springframework.http.HttpStatus;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;
import java.util.List;
import java.util.Map;

@RestController
@RequestMapping("/api")
public class Api {
    private final Ledger ledger;
    private final JdbcTemplate db;
    private final ReviewAccess access;
    private final CrossDay crossDay;
    Api(Ledger ledger, JdbcTemplate db, ReviewAccess access,CrossDay crossDay) {
        this.crossDay=crossDay;
        this.ledger=ledger;
        this.db=db;
        this.access=access;
    }
    @GetMapping("/reviewer")
    public org.springframework.http.ResponseEntity<Reviewer> reviewer(
            @RequestHeader(value="Authorization",required=false) String auth) {
        return org.springframework.http.ResponseEntity.ok().cacheControl(org.springframework.http.CacheControl.noStore())
                .body(access.identify(auth));
    }
    @GetMapping("/batches") public List<Batch> list() { return ledger.all(); }
    @PostMapping("/batches")
    public Id create(@RequestHeader(value="Idempotency-Key",required=false) String key, @RequestBody Import data) {
        return ledger.create(key,data);
    }
    @GetMapping("/batches/{id}") public Detail detail(@PathVariable String id) { return ledger.detail(id); }
    @GetMapping("/batches/{id}/cross-day") public CrossDayView crossDay(@PathVariable String id) { return crossDay.view(id); }
    @PostMapping("/cross-day/confirm") public CrossDayMatch confirm(@RequestBody Confirmation input,
            @RequestHeader(value="Authorization",required=false) String auth) {
        return crossDay.confirm(input,access.require(auth));
    }
    @GetMapping("/batches/{id}/handoff.csv")
    public org.springframework.http.ResponseEntity<byte[]> handoff(@PathVariable String id) {
        byte[] csv=ledger.handoff(id);
        return org.springframework.http.ResponseEntity.ok().cacheControl(org.springframework.http.CacheControl.noStore())
            .contentType(org.springframework.http.MediaType.parseMediaType("text/csv;charset=UTF-8"))
            .header("Content-Disposition","attachment; filename=\"recon-handoff-"+id.replaceAll("[^A-Za-z0-9-]","_")+".csv\"")
            .body(csv);
    }
    @PostMapping("/batches/{id}/runs") public Run run(@PathVariable String id) { return ledger.enqueue(id); }
    @GetMapping("/batches/{id}/payments")
    public List<Payment> evidence(@PathVariable String id,@RequestParam String orderRef) {
        return db.query("SELECT bank_ref,order_ref,cents FROM payment_lines WHERE batch_id=? AND order_ref=? ORDER BY bank_ref",
            (rs,i)->new Payment(rs.getString(1),rs.getString(2),rs.getLong(3)),id,orderRef);
    }
    @PostMapping("/issues/{id}/decision") @ResponseStatus(HttpStatus.NO_CONTENT)
    public void decide(@PathVariable String id,@RequestBody Decision input,
                       @RequestHeader(value="Authorization",required=false) String auth) {
        ledger.decide(id,input,access.require(auth));
    }
    @ExceptionHandler(ResponseStatusException.class)
    public org.springframework.http.ResponseEntity<?> invalid(ResponseStatusException e) {
        return org.springframework.http.ResponseEntity.status(e.getStatusCode()).body(Map.of("message",e.getReason()));
    }
    @ExceptionHandler(HttpMessageNotReadableException.class) @ResponseStatus(HttpStatus.BAD_REQUEST)
    public Map<String,String> invalidBody() { return Map.of("message","请求格式错误，请核对字段和金额"); }
}

