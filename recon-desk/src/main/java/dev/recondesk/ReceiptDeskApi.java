package dev.recondesk;

import java.time.LocalDate;
import java.util.List;
import org.springframework.web.bind.annotation.*;

@RestController
@RequestMapping("/api")
public class ReceiptDeskApi {
    private final ReceiptWatches watches;
    private final ReviewAccess access;

    ReceiptDeskApi(ReceiptWatches watches, ReviewAccess access) {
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

    @PostMapping("/settlements/{id}/receipt-watch/receipt")
    public ReceiptWatches.Detail attach(@PathVariable String id, @RequestBody ReceiptWatches.LinkInput input,
            @RequestHeader(value="Authorization",required=false) String auth) {
        return watches.attach(id,input,access.require(auth));
    }

    @GetMapping("/batches/{id}/receipt-watches")
    public List<ReceiptWatches.Row> due(@PathVariable String id, @RequestParam LocalDate through) {
        return watches.due(id,through);
    }
}
