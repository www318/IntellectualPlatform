package com.ipx.identity.feishu;

import com.ipx.identity.security.TenantContext;
import jakarta.validation.Valid;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.NotNull;
import java.util.List;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.security.core.annotation.AuthenticationPrincipal;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;

@RestController
@RequestMapping("/api/v1/feishu/bindings")
public class FeishuBindingController {
    private final BindingService service;
    private final TenantContext context;
    public FeishuBindingController(BindingService service,TenantContext context){this.service=service;this.context=context;}
    public record CreateRequest(@NotBlank String appId,@NotBlank String openId,@NotNull UUID userId,@NotNull UUID agentId) {}
    public record BindingView(UUID id,String appId,String openId,UUID userId,UUID agentId,boolean enabled) {}
    @GetMapping public List<BindingView> list(@AuthenticationPrincipal Jwt jwt){return service.list(context.tenantId(jwt));}
    @PostMapping @ResponseStatus(HttpStatus.CREATED)
    public BindingView create(@AuthenticationPrincipal Jwt jwt,@Valid @RequestBody CreateRequest body){return service.create(context.tenantId(jwt),context.userId(jwt),body);}
    @DeleteMapping("/{bindingId}") @ResponseStatus(HttpStatus.NO_CONTENT)
    public void delete(@AuthenticationPrincipal Jwt jwt,@PathVariable UUID bindingId){service.delete(context.tenantId(jwt),context.userId(jwt),bindingId);}
}

@Service
class BindingService {
    private final JdbcTemplate jdbc;
    private final TenantContext context;
    BindingService(JdbcTemplate jdbc,TenantContext context){this.jdbc=jdbc;this.context=context;}

    @Transactional(readOnly=true)
    @PreAuthorize("hasAuthority('agent:manage')")
    public List<FeishuBindingController.BindingView> list(UUID tenant){
        context.set(tenant);
        return jdbc.query("SELECT id,app_id,open_id,user_id,agent_id,enabled FROM feishu_user_bindings WHERE tenant_id=? ORDER BY created_at DESC",
            (rs,n)->new FeishuBindingController.BindingView(rs.getObject(1,UUID.class),rs.getString(2),rs.getString(3),rs.getObject(4,UUID.class),rs.getObject(5,UUID.class),rs.getBoolean(6)),tenant);
    }

    @Transactional
    @PreAuthorize("hasAuthority('agent:manage')")
    public FeishuBindingController.BindingView create(UUID tenant,UUID actor,FeishuBindingController.CreateRequest body){
        context.set(tenant);
        Integer userCount=jdbc.queryForObject("SELECT count(*) FROM users WHERE tenant_id=? AND id=? AND status='active'",Integer.class,tenant,body.userId());
        if(userCount==null || userCount==0)throw new ResponseStatusException(HttpStatus.NOT_FOUND,"Active tenant user not found");
        var existing=jdbc.query("SELECT id,enabled FROM feishu_user_bindings WHERE tenant_id=? AND app_id=? AND open_id=?",
            (rs,n)->new Object[]{rs.getObject(1,UUID.class),rs.getBoolean(2)},tenant,body.appId(),body.openId());
        if(!existing.isEmpty() && (boolean)existing.get(0)[1])throw new ResponseStatusException(HttpStatus.CONFLICT,"Feishu identity is already bound");
        UUID id=existing.isEmpty()?UUID.randomUUID():(UUID)existing.get(0)[0];
        if(existing.isEmpty()){
            try {jdbc.update("INSERT INTO feishu_user_bindings(id,tenant_id,app_id,open_id,user_id,agent_id) VALUES(?,?,?,?,?,?)",id,tenant,body.appId(),body.openId(),body.userId(),body.agentId());}
            catch(DataIntegrityViolationException error){throw new ResponseStatusException(HttpStatus.CONFLICT,"Feishu identity is already bound",error);}
        } else jdbc.update("UPDATE feishu_user_bindings SET user_id=?,agent_id=?,enabled=true WHERE tenant_id=? AND id=?",body.userId(),body.agentId(),tenant,id);
        audit(tenant,actor,"feishu.binding.create",id);
        return new FeishuBindingController.BindingView(id,body.appId(),body.openId(),body.userId(),body.agentId(),true);
    }

    @Transactional
    @PreAuthorize("hasAuthority('agent:manage')")
    public void delete(UUID tenant,UUID actor,UUID id){
        context.set(tenant);
        int changed=jdbc.update("UPDATE feishu_user_bindings SET enabled=false WHERE tenant_id=? AND id=? AND enabled=true",tenant,id);
        if(changed==0)throw new ResponseStatusException(HttpStatus.NOT_FOUND,"Binding not found");
        audit(tenant,actor,"feishu.binding.delete",id);
    }

    private void audit(UUID tenant,UUID actor,String action,UUID id){jdbc.update("INSERT INTO audit_logs(tenant_id,actor_user_id,action,resource_type,resource_id) VALUES(?, ?, ?,'feishu_binding',?)",tenant,actor,action,id.toString());}
}
