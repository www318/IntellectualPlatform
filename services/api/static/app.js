const state = { token: localStorage.getItem('ipx_token'), mode: 'register', knowledgeBases: [], activeKb: null, conversationId: null };
const $ = (id) => document.getElementById(id);
const api = async (path, options = {}) => {
  const headers = new Headers(options.headers || {});
  if (state.token) headers.set('Authorization', `Bearer ${state.token}`);
  if (options.body && !(options.body instanceof FormData)) headers.set('Content-Type', 'application/json');
  const response = await fetch(`/api${path}`, { ...options, headers });
  if (response.status === 401 && state.token) logout();
  if (!response.ok) {
    const body = await response.json().catch(() => ({}));
    throw new Error(body.detail || `请求失败 (${response.status})`);
  }
  return response.status === 204 ? null : response.json();
};
const toast = (message) => { const node = $('toast'); node.textContent = message; node.classList.add('show'); setTimeout(() => node.classList.remove('show'), 2600); };
function setMode(mode) {
  state.mode = mode;
  document.querySelectorAll('.tab').forEach(tab => tab.classList.toggle('selected', tab.dataset.mode === mode));
  $('tenant-field').hidden = mode === 'login'; $('name-field').hidden = mode === 'login';
  $('tenant-slug-field').hidden = mode !== 'login';
  $('tenant-slug-field').querySelector('input').value = localStorage.getItem('ipx_tenant_slug') || '';
  $('tenant-field').querySelector('input').required = mode === 'register'; $('name-field').querySelector('input').required = mode === 'register';
  $('auth-submit').textContent = mode === 'register' ? '创建账户' : '登录'; $('auth-error').textContent = '';
}
document.querySelectorAll('.tab').forEach(tab => tab.addEventListener('click', () => setMode(tab.dataset.mode)));
function logout() { state.token = null; localStorage.removeItem('ipx_token'); $('workspace').hidden = true; $('admin-workspace').hidden = true; $('admin-nav').hidden = true; $('auth-panel').hidden = false; $('new-kb').hidden = true; $('logout').hidden = true; $('profile-name').textContent = '欢迎使用'; $('profile-email').textContent = '请先创建账户'; }
async function refreshProfile() {
  try { const user = await api('/auth/me'); $('profile-name').textContent = user.display_name; $('profile-email').textContent = user.email; $('auth-panel').hidden = true; $('workspace').hidden = false; $('new-kb').hidden = false; $('logout').hidden = false; $('admin-nav').hidden = !(user.roles || []).includes('admin'); await loadKnowledgeBases(); }
  catch { logout(); }
}
$('admin-nav').addEventListener('click', async () => {
  $('workspace').hidden = true; $('admin-workspace').hidden = false; $('new-kb').hidden = true;
  try { await Promise.all([loadOrganizations(), loadAudit(), loadWorkflows()]); } catch (error) { toast(error.message); }
});
document.querySelector('.nav.active').addEventListener('click', () => { $('admin-workspace').hidden = true; $('workspace').hidden = false; $('new-kb').hidden = false; });
async function loadOrganizations() {
  const organizations = await api('/organizations');
  $('org-list').innerHTML = organizations.length ? organizations.map(org => `<div class="doc-row"><div class="kb-icon">⌂</div><div class="doc-info"><strong>${escapeHtml(org.name)}</strong><small>${org.department_count} 个部门</small></div></div>`).join('') : '<div class="doc-empty">还没有组织</div>';
}
async function loadAudit() {
  const logs = await api('/audit-logs?limit=30');
  $('audit-list').innerHTML = logs.length ? logs.map(item => `<div class="doc-row"><div class="file-icon">${escapeHtml(item.action)}</div><div class="doc-info"><strong>${escapeHtml(item.resource_type)} · ${escapeHtml(item.resource_id.slice(0,8))}</strong><small>${escapeHtml(item.created_at)}</small></div></div>`).join('') : '<div class="doc-empty">暂无审计记录</div>';
}
const sampleWorkflow = {nodes:[
  {id:'crm',type:'DATA_SET',data:{value:10}},
  {id:'erp',type:'DATA_SET',data:{value:7}},
  {id:'sum',type:'DATA_SUM',depends_on:['crm','erp']},
  {id:'approved',type:'DATA_SET',depends_on:['sum'],condition:{source:'sum',operator:'equals',value:17},data:{value:'条件满足'}}
]};
$('workflow-definition').value = JSON.stringify(sampleWorkflow, null, 2);
async function loadWorkflows() {
  const items = await api('/v1/workflows');
  $('workflow-list').innerHTML = items.length ? items.map(item => `<div class="workflow-row"><div class="doc-info"><strong>${escapeHtml(item.name)}</strong><small>版本 ${item.active_version} · ${item.run_count} 次运行</small></div><button class="button primary workflow-run" data-id="${escapeHtml(item.id)}" ${item.active_version < 1 ? 'disabled' : ''}>运行</button><button class="button subtle workflow-history" data-id="${escapeHtml(item.id)}">历史</button></div>`).join('') : '<div class="doc-empty">尚无已创建的工作流</div>';
  document.querySelectorAll('.workflow-run').forEach(button => button.addEventListener('click', () => runWorkflow(button.dataset.id, button)));
  document.querySelectorAll('.workflow-history').forEach(button => button.addEventListener('click', () => loadWorkflowRuns(button.dataset.id)));
}
function readWorkflowDefinition() {
  const definition = JSON.parse($('workflow-definition').value);
  if (!definition || !Array.isArray(definition.nodes) || !definition.nodes.length) throw new Error('定义必须包含非空 nodes 数组');
  return definition;
}
$('validate-workflow').addEventListener('click', () => {
  try { readWorkflowDefinition(); toast('JSON 格式有效；保存时服务器还会校验 DAG 依赖与节点配置'); }
  catch (error) { toast(`定义无效：${error.message}`); }
});
$('refresh-workflows').addEventListener('click', () => loadWorkflows().catch(error => toast(error.message)));
$('workflow-create-form').addEventListener('submit', async event => {
  event.preventDefault(); const form = event.currentTarget; const submit = event.submitter; submit.disabled = true;
  try {
    const definition = readWorkflowDefinition(); const metadata = Object.fromEntries(new FormData(form));
    const created = await api('/v1/workflows', {method:'POST', body:JSON.stringify({...metadata, definition})});
    const published = await api(`/v1/workflows/${created.id}/versions`, {method:'POST', body:JSON.stringify(definition)});
    await loadWorkflows(); toast(`工作流已发布为 v${published.version}`);
  } catch (error) { toast(error.message); }
  finally { submit.disabled = false; }
});
async function runWorkflow(id, button) {
  button.disabled = true;
  try {
    const run = await api(`/v1/workflows/${id}/runs`, {method:'POST', body:JSON.stringify({})});
    $('workflow-run-detail').textContent = `运行已排队：${run.run_id}`;
    await loadWorkflowRuns(id, run.run_id); toast('工作流已提交到 Temporal');
  } catch (error) { toast(error.message); }
  finally { button.disabled = false; }
}
async function loadWorkflowRuns(id, followRunId = null) {
  try {
    const runs = await api(`/v1/workflows/${id}/runs?limit=20`);
    if (!runs.length) { $('workflow-run-detail').textContent = '暂无运行记录'; return; }
    const target = followRunId || runs[0].id;
    const detail = await api(`/v1/workflows/runs/${target}`);
    const nodeRows = (detail.nodes || []).map(node => `<div class="run-node"><span>${escapeHtml(node.node_id)}</span><span class="run-status ${escapeHtml((node.status || '').toLowerCase())}">${escapeHtml(node.status)}</span><code>${escapeHtml(JSON.stringify(node.output ?? node.error ?? ''))}</code></div>`).join('');
    $('workflow-run-detail').innerHTML = `<div class="run-summary"><strong>${escapeHtml(detail.status)}</strong><small>${escapeHtml(detail.id)}</small></div>${detail.error ? `<p class="run-error">${escapeHtml(detail.error)}</p>` : ''}<div class="run-nodes">${nodeRows || '<div class="doc-empty">节点尚未开始</div>'}</div><details><summary>输出 JSON</summary><pre>${escapeHtml(JSON.stringify(detail.result, null, 2))}</pre></details><div class="run-history">${runs.map(run => `<button class="run-link" data-id="${escapeHtml(run.id)}">${escapeHtml(run.status)} · ${escapeHtml(run.started_at || run.created_at || '')}</button>`).join('')}</div>`;
    document.querySelectorAll('.run-link').forEach(button => button.addEventListener('click', () => loadWorkflowRuns(id, button.dataset.id)));
    if (followRunId && ['QUEUED','RUNNING'].includes(detail.status)) setTimeout(() => loadWorkflowRuns(id, followRunId), 1500);
  } catch (error) { $('workflow-run-detail').textContent = error.message; }
}
$('org-form').addEventListener('submit', async event => {
  event.preventDefault(); const form=event.currentTarget; const data=Object.fromEntries(new FormData(form));
  try { await api('/organizations', {method:'POST', body:JSON.stringify(data)}); form.reset(); await Promise.all([loadOrganizations(),loadAudit()]); toast('组织已添加'); }
  catch(error) { toast(error.message); }
});
$('logout').addEventListener('click', logout);
$('auth-form').addEventListener('submit', async (event) => {
  event.preventDefault(); $('auth-error').textContent = '';
  const data = Object.fromEntries(new FormData(event.currentTarget));
  const payload = state.mode === 'register' ? data : { email: data.email, password: data.password, tenant_slug: data.tenant_slug || localStorage.getItem('ipx_tenant_slug') || undefined };
  try { const result = await api(`/auth/${state.mode}`, { method: 'POST', body: JSON.stringify(payload) }); state.token = result.access_token; localStorage.setItem('ipx_token', state.token); if(result.tenant_slug){localStorage.setItem('ipx_tenant_slug',result.tenant_slug);$('tenant-slug-field').querySelector('input').value=result.tenant_slug;} await refreshProfile(); }
  catch (error) { $('auth-error').textContent = error.message; }
});
async function loadKnowledgeBases() {
  state.knowledgeBases = await api('/knowledge-bases'); $('kb-count').textContent = state.knowledgeBases.length; renderKnowledgeBases();
}
function renderKnowledgeBases() {
  const query = $('filter-kb').value.toLowerCase();
  const items = state.knowledgeBases.filter(kb => `${kb.name} ${kb.description}`.toLowerCase().includes(query));
  $('kb-grid').innerHTML = items.map(kb => `<article class="kb-card" data-id="${kb.id}"><div class="kb-card-top"><div class="kb-icon">▤</div><span class="card-arrow">↗</span></div><h3>${escapeHtml(kb.name)}</h3><p>${escapeHtml(kb.description || '暂无描述')}</p><div class="card-meta"><span>${kb.document_count} 个文档</span><span>知识库</span></div></article>`).join('');
  $('empty-state').hidden = state.knowledgeBases.length > 0;
  document.querySelectorAll('.kb-card').forEach(card => card.addEventListener('click', () => openKnowledgeBase(card.dataset.id)));
}
function escapeHtml(value) { return String(value).replace(/[&<>"']/g, char => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[char])); }
$('filter-kb').addEventListener('input', renderKnowledgeBases);
function showKbDialog() { $('kb-dialog').showModal(); }
$('new-kb').addEventListener('click', showKbDialog); $('empty-create').addEventListener('click', showKbDialog);
$('kb-form').addEventListener('submit', async (event) => {
  if (event.submitter?.value === 'cancel') return;
  event.preventDefault(); const form = event.currentTarget; const data = Object.fromEntries(new FormData(form));
  try { await api('/knowledge-bases', { method: 'POST', body: JSON.stringify(data) }); $('kb-dialog').close(); form.reset(); await loadKnowledgeBases(); toast('知识库已创建'); }
  catch (error) { toast(error.message); }
});
async function openKnowledgeBase(id) {
  state.activeKb = state.knowledgeBases.find(kb => kb.id === id); if (!state.activeKb) return;
  state.conversationId = null;
  $('detail-name').textContent = state.activeKb.name; $('detail-description').textContent = state.activeKb.description || '暂无描述'; $('answer-box').hidden = true; $('question').value = '';
  $('detail-dialog').showModal(); await loadDocuments();
}
async function loadDocuments() {
  const docs = await api(`/knowledge-bases/${state.activeKb.id}/documents`);
  $('documents').innerHTML = docs.length ? docs.map(doc => `<div class="doc-row"><div class="file-icon">${escapeHtml(doc.filename.split('.').pop().toUpperCase())}</div><div class="doc-info"><strong>${escapeHtml(doc.filename)} · v${doc.version}</strong><small>${formatBytes(doc.byte_size)} · ${escapeHtml(doc.status)} · ${escapeHtml(doc.checksum.slice(0,12))}</small></div><button class="doc-download" data-id="${doc.id}" title="下载文档">↓</button><button class="doc-remove" data-id="${doc.id}" title="删除文档">×</button></div>`).join('') : '<div class="doc-empty">上传文档后即可开始检索</div>';
  document.querySelectorAll('.doc-download').forEach(button => button.addEventListener('click', async () => { try { const result = await api(`/documents/${button.dataset.id}/download-url`); window.open(result.download_url, '_blank', 'noopener'); } catch (error) { toast(error.message); } }));
  document.querySelectorAll('.doc-remove').forEach(button => button.addEventListener('click', async () => { try { await api(`/documents/${button.dataset.id}`, { method: 'DELETE' }); await loadDocuments(); await loadKnowledgeBases(); toast('文档已删除'); } catch (error) { toast(error.message); } }));
}
function formatBytes(bytes) { return bytes < 1024 ? `${bytes} B` : `${(bytes / 1024).toFixed(1)} KB`; }
$('upload-file').addEventListener('change', async (event) => {
  const file = event.target.files[0]; if (!file) return;
  try {
    const digest = await crypto.subtle.digest('SHA-256', await file.arrayBuffer());
    const checksum = [...new Uint8Array(digest)].map(byte => byte.toString(16).padStart(2, '0')).join('');
    const mediaType = file.type || (file.name.toLowerCase().endsWith('.pdf') ? 'application/pdf' : 'text/plain');
    const signed = await api(`/knowledge-bases/${state.activeKb.id}/uploads/presign`, { method: 'POST', body: JSON.stringify({ filename: file.name, media_type: mediaType, byte_size: file.size, sha256: checksum }) });
    const uploaded = await fetch(signed.upload_url, { method: 'PUT', headers: signed.headers, body: file });
    if (!uploaded.ok) throw new Error(`RustFS upload failed (${uploaded.status})`);
    await api(`/documents/${signed.document_id}/complete`, { method: 'POST' });
    await loadDocuments(); await loadKnowledgeBases(); toast('文档已上传并解析');
  }
  catch (error) { toast(error.message); } finally { event.target.value = ''; }
});
$('query-form').addEventListener('submit', async (event) => {
  event.preventDefault(); const button = event.submitter; button.disabled = true; button.textContent = '正在检索…';
  try {
    const result = await api(`/knowledge-bases/${state.activeKb.id}/agent`, { method: 'POST', body: JSON.stringify({ question: $('question').value, conversation_id: state.conversationId }) });
    state.conversationId = result.conversation_id;
    const trace = result.plan.map(step => `步骤 ${step.step} · ${step.action} · ${step.status}`).join('\n');
    const conversation = await api(`/agent/conversations/${state.conversationId}`);
    const history = conversation.messages.map(message => `<div class="conversation-message ${message.role}"><strong>${message.role === 'user' ? '你' : 'IPX Agent'}</strong><br>${escapeHtml(message.content)}${message.role === 'assistant' ? message.citations.map(item => `<div class="citation"><strong>${escapeHtml(item.filename)}${item.page_start ? ` · 第 ${item.page_start}${item.page_end && item.page_end !== item.page_start ? `—${item.page_end}` : ''} 页` : ''} · 片段 ${(item.chunk_index || 0) + 1}</strong><br>${escapeHtml(item.text)}</div>`).join('') : ''}</div>`).join('');
    $('answer-box').innerHTML = `<strong>Agent 执行轨迹</strong><br>${escapeHtml(trace)}<hr>${history}`; $('answer-box').hidden = false;
  } catch (error) { toast(error.message); } finally { button.disabled = false; button.innerHTML = '检索并回答 <span>→</span>'; }
});
$('back-kbs').addEventListener('click', () => { $('detail-dialog').close(); loadKnowledgeBases(); }); $('close-detail').addEventListener('click', () => $('detail-dialog').close());
if (state.token) refreshProfile(); else setMode('register');
