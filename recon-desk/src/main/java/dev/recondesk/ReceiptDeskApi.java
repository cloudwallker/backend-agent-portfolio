package dev.recondesk;

import java.time.LocalDate;
import java.util.List;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/api")
public class ReceiptDeskApi {
    private final ReceiptWatches watches;
    private final ReviewAccess access;

    private final WatchHandoffs handoffs;

    private final ReceiptCandidates candidates;

    ReceiptDeskApi(ReceiptWatches watches, ReviewAccess access, WatchHandoffs handoffs, ReceiptCandidates candidates) {
        this.candidates=candidates;
        this.handoffs=handoffs;
        this.watches=watches;
        this.access=access;
    }

    @GetMapping("/settlements/{id}/receipt-watch")
    public ReceiptWatches.Detail detail(@PathVariable String id) { return watches.detail(id); }

    @PostMapping("/settlements/{id}/receipt-watch")
    public ReceiptWatches.Detail open(@PathVariable String id, @RequestBody ReceiptWatches.Open input,
            @RequestHeader(value="Authorization",required=false) String auth) {
        return watches.open(id,input,access.require(auth));
    }

    @GetMapping("/settlements/{id}/receipt-watch/candidates")
    public ReceiptCandidates.Result candidates(@PathVariable String id,@RequestParam(defaultValue="10") int limit) {
        return candidates.search(id,limit);
    }

    @PostMapping("/settlements/{id}/receipt-watch/receipt")
    public ReceiptWatches.Detail attach(@PathVariable String id, @RequestBody ReceiptWatches.LinkInput input,
            @RequestHeader(value="Authorization",required=false) String auth) {
        return watches.attach(id,input,access.require(auth));
    }

    @GetMapping("/receipt-watch/reviewers")
    public List<String> reviewers(@RequestHeader(value="Authorization",required=false) String auth) {
        var reviewer=access.require(auth);
        ReceiptWatches.requirePersonal(reviewer);
        return access.reviewerNames().stream().filter(name->!name.equals(reviewer.reviewer())).toList();
    }

    @GetMapping("/settlements/{id}/receipt-watch/handoffs")
    public WatchHandoffs.State ownership(@PathVariable String id) {
        return handoffs.state(id);
    }

    @PostMapping("/settlements/{id}/receipt-watch/handoffs")
    public WatchHandoffs.Entry handoff(@PathVariable String id,@RequestBody WatchHandoffs.Request input,
            @RequestHeader(value="Authorization",required=false) String auth) {
        return handoffs.transfer(id,input,access.require(auth));
    }

    @GetMapping("/batches/{id}/receipt-watches")
    public List<ReceiptWatches.Row> due(@PathVariable String id, @RequestParam LocalDate through) {
        return watches.due(id,through);
    }
}
