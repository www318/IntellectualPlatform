package com.ipx.identity.organization;

import static com.ipx.identity.organization.OrganizationDtos.*;
import com.ipx.identity.security.TenantContext;
import java.util.List;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

@Service
public class OrganizationService {
    private final JdbcTemplate jdbc;
    private final TenantContext context;
    public OrganizationService(JdbcTemplate jdbc,TenantContext context){this.jdbc=jdbc;this.context=context;}

    @Transactional(readOnly=true)
    @PreAuthorize("hasAuthority('identity:read')")
    public List<OrgView> list(UUID tenant){context.set(tenant);return jdbc.query("SELECT id,name FROM organizations WHERE tenant_id=? ORDER BY name",(r,n)->new OrgView(r.getObject(1,UUID.class),r.getString(2)),tenant);}

    @Transactional
    @PreAuthorize("hasAuthority('identity:write')")
    public OrgView create(UUID tenant,UUID actor,OrganizationRequest body){context.set(tenant);UUID id=UUID.randomUUID();
        jdbc.update("INSERT INTO organizations(id,tenant_id,name) VALUES(?,?,?)",id,tenant,body.name());
        audit(tenant,actor,"organization.create","organization",id);
        return new OrgView(id,body.name());
    }

    @Transactional
    @PreAuthorize("hasAuthority('identity:write')")
    public DepartmentView createDepartment(UUID tenant,UUID actor,UUID org,DepartmentRequest body){context.set(tenant);
        if(jdbc.queryForObject("SELECT count(*) FROM organizations WHERE tenant_id=? AND id=?",Integer.class,tenant,org)==0)throw notFound();
        if(body.parentDepartmentId()!=null && jdbc.queryForObject("SELECT count(*) FROM departments WHERE tenant_id=? AND organization_id=? AND id=?",Integer.class,tenant,org,body.parentDepartmentId())==0)throw new ResponseStatusException(HttpStatus.BAD_REQUEST,"Parent department must belong to the same organization and tenant");
        UUID id=UUID.randomUUID();jdbc.update("INSERT INTO departments(id,tenant_id,organization_id,name,parent_department_id) VALUES(?,?,?,?,?)",id,tenant,org,body.name(),body.parentDepartmentId());
        audit(tenant,actor,"department.create","department",id);return new DepartmentView(id,org,body.parentDepartmentId(),body.name(),0);
    }

    @Transactional(readOnly=true)
    @PreAuthorize("hasAuthority('identity:read')")
    public List<DepartmentView> tree(UUID tenant,UUID org){context.set(tenant);
        if(jdbc.queryForObject("SELECT count(*) FROM organizations WHERE tenant_id=? AND id=?",Integer.class,tenant,org)==0)throw notFound();
        return jdbc.query("WITH RECURSIVE tree AS (SELECT id,organization_id,parent_department_id,name,0 AS depth FROM departments WHERE tenant_id=? AND organization_id=? AND parent_department_id IS NULL UNION ALL SELECT d.id,d.organization_id,d.parent_department_id,d.name,t.depth+1 FROM departments d JOIN tree t ON d.parent_department_id=t.id WHERE d.tenant_id=?) SELECT id,organization_id,parent_department_id,name,depth FROM tree ORDER BY depth,name",(r,n)->new DepartmentView(r.getObject(1,UUID.class),r.getObject(2,UUID.class),r.getObject(3,UUID.class),r.getString(4),r.getInt(5)),tenant,org,tenant);
    }

    @Transactional
    @PreAuthorize("hasAuthority('identity:write')")
    public void addMember(UUID tenant,UUID actor,UUID department,String email,String role){context.set(tenant);
        if(!List.of("owner","manager","member").contains(role))throw new ResponseStatusException(HttpStatus.BAD_REQUEST,"Invalid department role");
        UUID user=jdbc.query("SELECT id FROM users WHERE tenant_id=? AND lower(email)=lower(?) AND status='active'",(r,n)->r.getObject(1,UUID.class),tenant,email).stream().findFirst().orElseThrow(OrganizationService::notFound);
        jdbc.update("INSERT INTO department_members(tenant_id,department_id,user_id,member_role) SELECT ?,d.id,?,? FROM departments d WHERE d.tenant_id=? AND d.id=? ON CONFLICT(department_id,user_id) DO UPDATE SET member_role=EXCLUDED.member_role",tenant,user,role,tenant,department);
        audit(tenant,actor,"department.member.add","department",department);
    }

    @Transactional
    @PreAuthorize("hasAuthority('identity:write')")
    public void removeMember(UUID tenant,UUID actor,UUID department,UUID user){context.set(tenant);
        int changed=jdbc.update("DELETE FROM department_members WHERE tenant_id=? AND department_id=? AND user_id=?",tenant,department,user);
        if(changed==0)throw notFound();audit(tenant,actor,"department.member.remove","department",department);
    }
    private void audit(UUID tenant,UUID actor,String action,String type,UUID id){jdbc.update("INSERT INTO audit_logs(tenant_id,actor_user_id,action,resource_type,resource_id) VALUES(?,?,?,?,?)",tenant,actor,action,type,id.toString());}
    private static ResponseStatusException notFound(){return new ResponseStatusException(HttpStatus.NOT_FOUND,"Tenant resource not found");}
}
