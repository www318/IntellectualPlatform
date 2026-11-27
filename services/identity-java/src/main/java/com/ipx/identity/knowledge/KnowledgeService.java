package com.ipx.identity.knowledge;

import static com.ipx.identity.knowledge.KnowledgeDtos.*;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.ipx.identity.security.TenantContext;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.security.access.prepost.PreAuthorize;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.server.ResponseStatusException;

@Service
public class KnowledgeService {
    private final JdbcTemplate jdbc; private final TenantContext context; private final ObjectMapper json;
    public KnowledgeService(JdbcTemplate jdbc,TenantContext context,ObjectMapper json){this.jdbc=jdbc;this.context=context;this.json=json;}

    @Transactional(readOnly=true) @PreAuthorize("hasAuthority('knowledge:read')")
    public List<BaseView> list(UUID tenant,UUID user){context.set(tenant);return jdbc.query("SELECT k.id,k.name,k.description,k.created_at FROM knowledge_bases k LEFT JOIN knowledge_base_members m ON m.tenant_id=k.tenant_id AND m.knowledge_base_id=k.id AND m.user_id=? WHERE k.tenant_id=? AND k.deleted_at IS NULL AND (k.created_by=? OR m.user_id IS NOT NULL) ORDER BY k.created_at DESC",(r,n)->new BaseView(r.getString(1),r.getString(2),r.getString(3),r.getTimestamp(4).toInstant().toString()),user,tenant,user);}

    @Transactional @PreAuthorize("hasAuthority('knowledge:write')")
    public BaseView create(UUID tenant,UUID user,BaseRequest body){context.set(tenant);UUID id=UUID.randomUUID();jdbc.update("INSERT INTO knowledge_bases(id,tenant_id,name,description,created_by) VALUES(?,?,?,?,?)",id,tenant,body.name(),body.description()==null?"":body.description(),user);jdbc.update("INSERT INTO knowledge_base_members(tenant_id,knowledge_base_id,user_id,access_level) VALUES(?,?,?,'admin')",tenant,id,user);audit(tenant,user,"knowledge.create","knowledge_base",id);return jdbc.queryForObject("SELECT id,name,description,created_at FROM knowledge_bases WHERE id=?",(r,n)->new BaseView(r.getString(1),r.getString(2),r.getString(3),r.getTimestamp(4).toInstant().toString()),id);}

    @Transactional @PreAuthorize("hasAuthority('knowledge:write')")
    public void member(UUID tenant,UUID actor,UUID kb,String email,String level){context.set(tenant);requireKbAdmin(tenant,actor,kb);UUID user=jdbc.query("SELECT id FROM users WHERE tenant_id=? AND lower(email)=lower(?) AND status='active'",(r,n)->r.getObject(1,UUID.class),tenant,email).stream().findFirst().orElseThrow(KnowledgeService::notFound);jdbc.update("INSERT INTO knowledge_base_members(tenant_id,knowledge_base_id,user_id,access_level) VALUES(?,?,?,?) ON CONFLICT(knowledge_base_id,user_id) DO UPDATE SET access_level=EXCLUDED.access_level",tenant,kb,user,level);audit(tenant,actor,"knowledge.member.set","knowledge_base",kb);}

    @Transactional @PreAuthorize("hasAuthority('knowledge:write')")
    public Map<String,Object> registerDocument(UUID tenant,UUID actor,UUID kb,DocumentRequest body){context.set(tenant);requireKbWrite(tenant,actor,kb);String requiredPrefix=tenant+"/";if(!body.objectKey().startsWith(requiredPrefix))throw new ResponseStatusException(HttpStatus.BAD_REQUEST,"Object key must be tenant scoped");UUID doc=UUID.randomUUID(),job=UUID.randomUUID();jdbc.update("INSERT INTO documents(id,tenant_id,knowledge_base_id,filename,media_type,object_key,created_by) VALUES(?,?,?,?,?,?,?)",doc,tenant,kb,body.filename(),body.mediaType(),body.objectKey(),actor);jdbc.update("INSERT INTO document_versions(tenant_id,document_id,version,object_key,sha256,byte_size,created_by) VALUES(?,?,1,?,?,?,?)",tenant,doc,body.objectKey(),body.sha256().toLowerCase(),body.byteSize(),actor);String key=doc+":1";jdbc.update("INSERT INTO ingestion_jobs(id,tenant_id,document_id,version,idempotency_key) VALUES(?,?,?,1,?)",job,tenant,doc,key);try{jdbc.update("INSERT INTO outbox_events(tenant_id,aggregate_type,aggregate_id,event_type,payload) VALUES(?,'document',?,'ipx.document.uploaded.v1',?::jsonb)",tenant,doc,json.writeValueAsString(Map.of("document_id",doc.toString(),"knowledge_base_id",kb.toString(),"object_key",body.objectKey(),"sha256",body.sha256().toLowerCase(),"version",1)));}catch(Exception e){throw new IllegalStateException("Could not serialize document event",e);}audit(tenant,actor,"document.register","document",doc);return Map.of("id",doc.toString(),"version",1,"status","queued","job_id",job.toString());}

    private void requireKbAdmin(UUID tenant,UUID actor,UUID kb){int ok=jdbc.queryForObject("SELECT count(*) FROM knowledge_base_members WHERE tenant_id=? AND knowledge_base_id=? AND user_id=? AND access_level='admin'",Integer.class,tenant,kb,actor);if(ok==0)throw notFound();}
    private void requireKbWrite(UUID tenant,UUID actor,UUID kb){int ok=jdbc.queryForObject("SELECT count(*) FROM knowledge_bases k LEFT JOIN knowledge_base_members m ON m.tenant_id=k.tenant_id AND m.knowledge_base_id=k.id AND m.user_id=? WHERE k.tenant_id=? AND k.id=? AND k.deleted_at IS NULL AND (k.created_by=? OR m.access_level IN ('editor','admin'))",Integer.class,actor,tenant,kb,actor);if(ok==0)throw notFound();}
    private void audit(UUID tenant,UUID actor,String action,String type,UUID id){jdbc.update("INSERT INTO audit_logs(tenant_id,actor_user_id,action,resource_type,resource_id) VALUES(?,?,?,?,?)",tenant,actor,action,type,id.toString());}
    private static ResponseStatusException notFound(){return new ResponseStatusException(HttpStatus.NOT_FOUND,"Knowledge base not found or access denied");}
}
