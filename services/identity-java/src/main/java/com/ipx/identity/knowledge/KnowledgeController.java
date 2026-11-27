package com.ipx.identity.knowledge;

import static com.ipx.identity.knowledge.KnowledgeDtos.*;
import com.ipx.identity.security.TenantContext;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.web.bind.annotation.*;
import jakarta.validation.Valid;

@RestController @RequestMapping("/api/v1/knowledge-bases")
public class KnowledgeController {
    private final KnowledgeService knowledge; private final TenantContext context;
    public KnowledgeController(KnowledgeService knowledge,TenantContext context){this.knowledge=knowledge;this.context=context;}
    @GetMapping public List<BaseView> list(@AuthenticationPrincipal Jwt jwt){return knowledge.list(context.tenantId(jwt),context.userId(jwt));}
    @PostMapping @ResponseStatus(HttpStatus.CREATED) public BaseView create(@AuthenticationPrincipal Jwt jwt,@Valid @RequestBody BaseRequest body){return knowledge.create(context.tenantId(jwt),context.userId(jwt),body);}
    @PutMapping("/{kbId}/members") @ResponseStatus(HttpStatus.NO_CONTENT) public void member(@AuthenticationPrincipal Jwt jwt,@PathVariable UUID kbId,@Valid @RequestBody MemberRequest body){knowledge.member(context.tenantId(jwt),context.userId(jwt),kbId,body.email(),body.accessLevel());}
    @PostMapping("/{kbId}/documents") @ResponseStatus(HttpStatus.ACCEPTED) public Map<String,Object> document(@AuthenticationPrincipal Jwt jwt,@PathVariable UUID kbId,@Valid @RequestBody DocumentRequest body){return knowledge.registerDocument(context.tenantId(jwt),context.userId(jwt),kbId,body);}
}
