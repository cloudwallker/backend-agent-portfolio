package dev.recondesk;

import com.fasterxml.jackson.core.StreamReadFeature;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.json.JsonMapper;
import dev.recondesk.Models.Reviewer;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.List;
import java.util.regex.Pattern;
import org.springframework.core.env.Environment;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;

@Component
class ReviewAccess {
    private record Credential(String name, byte[] digest) {}
    private final List<Credential> credentials = new ArrayList<>();
    private static final Pattern TOKEN = Pattern.compile("[A-Za-z0-9_-]{24,256}");
    // Older databases used this stored name for the shared duty desk.
    static final String LEGACY_DESK_NAME = "本机演示员";
    static final Reviewer DEMO = new Reviewer("DEMO", "共享复核席", true);

    static String displayName(String mode, String storedName) {
        return "DEMO".equals(mode) && LEGACY_DESK_NAME.equals(storedName) ? DEMO.reviewer() : storedName;
    }

    ReviewAccess(Environment env) {
        String config = env.getProperty("RECON_REVIEWERS_JSON");
        if (config == null) return;
        JsonNode names;
        try {
            names = JsonMapper.builder().enable(StreamReadFeature.STRICT_DUPLICATE_DETECTION)
                .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS).build().readTree(config);
        } catch (Exception ignored) {
            throw invalidConfig();
        }
        if (names == null || !names.isObject() || names.isEmpty()) throw invalidConfig();
        names.fields().forEachRemaining(entry -> {
            String name = entry.getKey();
            String token = entry.getValue().textValue();
            if (!name.matches("[\\p{L}\\p{N}_. -]{1,40}") || !name.equals(name.trim()) || LEGACY_DESK_NAME.equals(name)
                || token == null || !TOKEN.matcher(token).matches()) throw invalidConfig();
            byte[] digest = hash(token);
            if (credentials.stream().anyMatch(c -> MessageDigest.isEqual(c.digest(),digest))) throw invalidConfig();
            credentials.add(new Credential(name,digest));
        });
    }

    private static IllegalArgumentException invalidConfig() {
        // Parser exceptions may contain the input. Never attach them to startup logs.
        return new IllegalArgumentException("RECON_REVIEWERS_JSON 格式无效，或身份、令牌重复");
    }

    private static byte[] hash(String token) {
        try { return MessageDigest.getInstance("SHA-256").digest(token.getBytes(StandardCharsets.US_ASCII)); }
        catch (NoSuchAlgorithmException e) { throw new IllegalStateException(e); }
    }

    Reviewer identify(String header) {
        if (header == null) return credentials.isEmpty() ? DEMO : new Reviewer("TOKEN",null,false);
        if (!header.regionMatches(true,0,"Bearer ",0,7) || !TOKEN.matcher(header.substring(7)).matches()) throw unauthorized();
        byte[] candidate = hash(header.substring(7));
        String reviewer = null;
        for (Credential credential : credentials) {
            if (MessageDigest.isEqual(candidate,credential.digest())) reviewer = credential.name();
        }
        if (reviewer == null) throw unauthorized();
        return new Reviewer("TOKEN",reviewer,true);
    }

    List<String> reviewerNames() {
        return credentials.stream().map(Credential::name).sorted().toList();
    }

    Reviewer require(String header) {
        Reviewer identity = identify(header);
        if (!identity.canApprove()) throw unauthorized();
        return identity;
    }

    private static ResponseStatusException unauthorized() {
        return new ResponseStatusException(HttpStatus.UNAUTHORIZED,"请使用有效的个人审批令牌");
    }
}

