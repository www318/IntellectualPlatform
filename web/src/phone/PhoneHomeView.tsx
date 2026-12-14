import type { PhoneConsoleModel } from "./usePhoneConsole";
import { TOOL_LABELS } from "./phone-utils";
import { ChevronIcon, GearIcon, LaptopIcon, MoonIcon, RefreshIcon, SearchIcon, SendIcon, SunIcon } from "./phone-icons";
import { ApprovalSheet, HomeDecisionCard, HomeRunRow } from "./phone-components";

/** 首页：设备、分组任务、知识库与输入区。从 PhoneConsole 原样拆出。 */
export function PhoneHomeView({ model }: { model: PhoneConsoleModel }) {
  const {
    activeCount, approval, approvalError, composer, composerError, createDefaultKnowledgeBase,
    decideApproval, decideApprovalInline, deciding, deviceOpen, devices, directTools, filter, gateway,
    homeError, homeLoading, inlineBusyId, invokeDeviceTool, knowledgeBases, loadHome, logout, noItems,
    onlineCount, openApproval, openRun, primaryDevice, search, searchTerm, selectedKb,
    sending, setComposer, setDeviceOpen, setFilter, setSearch, setSelectedKbId, setSettingsOpen,
    setTheme, setToolDeviceId, setToolError, setToolName, setToolPath, setToolResult, settingsOpen,
    setApproval, submitComposer, theme, toolBusy, toolDevice, toolError, toolName, toolPath, toolResult,
    user, visibleActiveRuns, visibleDecisionItems, visibleRecentRuns, visibleWaitingOnly, waitingCount,
  } = model;
return (
  <main className="phone-shell">
    <header className="ph-head">
      <div className="ph-brand">
        <span className="ph-logo">IPX</span>
        <h1>远程</h1>
      </div>
      <div className="ph-head-actions">
        <button className="ph-icon-btn" type="button" onClick={() => void loadHome()} aria-label="刷新" disabled={homeLoading}>
          <RefreshIcon />
        </button>
        <button
          className="ph-icon-btn"
          type="button"
          onClick={() => setTheme(theme === "dark" ? "light" : "dark")}
          aria-label={theme === "dark" ? "切换到浅色模式" : "切换到深色模式"}
          title={theme === "dark" ? "切换到浅色模式" : "切换到深色模式"}
        >
          {theme === "dark" ? <SunIcon /> : <MoonIcon />}
        </button>
        <button className="ph-icon-btn" type="button" onClick={() => setSettingsOpen(true)} aria-label="设置">
          <GearIcon />
        </button>
      </div>
    </header>

    <div className="ph-search">
      <SearchIcon />
      <input
        value={search}
        onChange={(event) => setSearch(event.target.value)}
        placeholder="搜索任务、Agent 或命令"
        aria-label="搜索任务"
      />
      {search && (
        <button type="button" onClick={() => setSearch("")} aria-label="清空搜索">
          ×
        </button>
      )}
    </div>

    <button className="ph-device-card" type="button" onClick={() => setDeviceOpen(true)}>
      <span className={`ph-device-icon${primaryDevice?.online ? " online" : ""}`}>
        <LaptopIcon />
      </span>
      <span className="ph-device-main">
        <span className="ph-device-name">{primaryDevice?.name ?? "还没有设备"}</span>
        <span className="ph-device-meta">
          <span className={`ph-dot${primaryDevice?.online ? " ok" : ""}`} />
          {gateway === "unreachable"
            ? "网关不可达"
            : primaryDevice?.online
              ? `在线${onlineCount > 1 ? ` · 共 ${onlineCount} 台` : ""}`
              : "离线"}
          {primaryDevice?.online ? ` · ${primaryDevice.capabilities.length} 项能力` : " · 在桌面端点连接"}
        </span>
      </span>
      <span className="ph-chevron"><ChevronIcon /></span>
    </button>

    <div className="ph-tabs" role="tablist">
      <button type="button" className={filter === "all" ? "on" : ""} onClick={() => setFilter("all")}>
        全部
      </button>
      {waitingCount > 0 && (
        <button type="button" className={filter === "waiting" ? "on" : ""} onClick={() => setFilter("waiting")}>
          等你决定
          <span className="ph-count">{waitingCount}</span>
        </button>
      )}
      {activeCount > 0 && (
        <button type="button" className={filter === "running" ? "on" : ""} onClick={() => setFilter("running")}>
          进行中
          <span className="ph-count run">{activeCount}</span>
        </button>
      )}
    </div>

    {homeError && <p className="ph-note danger">{homeError}</p>}

    {filter !== "running" && (visibleDecisionItems.length > 0 || visibleWaitingOnly.length > 0) && (
      <>
        <div className="ph-section-label">等你决定</div>
        <div className="ph-list">
          {visibleDecisionItems.map((item) => (
            <HomeDecisionCard
              key={item.approval.id}
              approval={item.approval}
              run={item.run}
              busy={inlineBusyId === item.approval.id}
              onOpen={() => openApproval(item.approval)}
              onAllow={() => void decideApprovalInline(item.approval, "approved")}
            />
          ))}
          {visibleWaitingOnly.map((run) => (
            <HomeRunRow key={run.id} run={run} onOpen={() => openRun(run.id)} />
          ))}
        </div>
      </>
    )}

    {filter !== "waiting" && visibleActiveRuns.length > 0 && (
      <>
        <div className="ph-section-label">进行中</div>
        <div className="ph-list">
          {visibleActiveRuns.map((run) => (
            <HomeRunRow key={run.id} run={run} onOpen={() => openRun(run.id)} />
          ))}
        </div>
      </>
    )}

    {filter === "all" && visibleRecentRuns.length > 0 && (
      <>
        <div className="ph-section-label">最近</div>
        <div className="ph-list">
          {visibleRecentRuns.map((run) => (
            <HomeRunRow key={run.id} run={run} onOpen={() => openRun(run.id)} />
          ))}
        </div>
      </>
    )}

    {noItems && !homeLoading && (
      <div className="ph-empty">
        <strong>
          {searchTerm
            ? "没有匹配的任务"
            : filter === "waiting"
              ? "没有等待你决定的项"
              : filter === "running"
                ? "没有正在运行的任务"
                : "还没有任务"}
        </strong>
        <span>
          {searchTerm
            ? "试试任务标题、Agent 或命令关键词。"
            : filter === "waiting"
              ? "Agent 都处理完了。"
              : filter === "running"
                ? "新任务下发后会出现在这里。"
                : "在下方输入一句话，让 Agent 开始工作。"}
        </span>
      </div>
    )}
    {homeLoading && noItems && <div className="ph-skeleton" />}

    {knowledgeBases.length > 0 && (
      <>
        <div className="ph-section-label">知识库</div>
        <div className="ph-kbs">
          {knowledgeBases.slice(0, 4).map((base) => (
            <button
              className={`ph-kb${selectedKb?.id === base.id ? " selected" : ""}`}
              type="button"
              key={base.id}
              onClick={() => setSelectedKbId(base.id)}
              aria-pressed={selectedKb?.id === base.id}
            >
              <span className="ph-kb-icon">{base.name.slice(0, 1)}</span>
              <span>
                <strong>{base.name}</strong>
                <span>{base.document_count} 个文档</span>
              </span>
            </button>
          ))}
        </div>
      </>
    )}

    <div className="ph-bottom-space" />

    <div className="ph-composer-wrap">
      {composerError && <p className="ph-note danger">{composerError}</p>}
      {!homeLoading && knowledgeBases.length === 0 && (
        <div className="ph-kb-empty">
          <span>还没有知识库，任务需要它来读取上下文。</span>
          <button type="button" onClick={() => void createDefaultKnowledgeBase()} disabled={sending}>
            创建「手机远程」
          </button>
        </div>
      )}
      <form className="ph-composer" onSubmit={submitComposer}>
        <button className="ph-plus" type="button" onClick={() => setDeviceOpen(true)} aria-label="设备与本地工具">
          +
        </button>
        <input
          value={composer}
          onChange={(event) => setComposer(event.target.value)}
          placeholder="想让 Agent 做什么…"
          disabled={sending}
        />
        <button className="ph-send" type="submit" disabled={sending || homeLoading || !composer.trim() || !selectedKb} aria-label="发送">
          <SendIcon />
        </button>
      </form>
      <div className="ph-composer-meta">
        <span className={`ph-dot${primaryDevice?.online ? " ok" : ""}`} />
        {primaryDevice ? (primaryDevice.online ? "设备在线" : "设备离线") : "未连接设备"}
        <span>·</span>
        {selectedKb?.name ?? "无知识库"}
      </div>
    </div>

    {deviceOpen && (
      <div className="ph-overlay" onClick={() => setDeviceOpen(false)}>
        <div className="ph-sheet" onClick={(event) => event.stopPropagation()}>
          <div className="ph-grab" />
          <div className="ph-sheet-head">
            <div>
              <h3>设备与本地工具</h3>
              <p>设备在线后，Agent 和手机才能调用它。</p>
            </div>
            <button className="ph-round-btn small" type="button" onClick={() => setDeviceOpen(false)}>×</button>
          </div>
          {devices.length === 0 ? (
            <div className="ph-empty tight">
              <strong>还没有注册设备</strong>
              <span>在桌面端「本地设备」页注册，并点击连接本机。</span>
            </div>
          ) : (
            <>
              <div className="ph-device-list">
                {devices.map((device) => (
                  <button
                    className={`ph-device-row${toolDevice?.id === device.id ? " selected" : ""}`}
                    type="button"
                    key={device.id}
                    onClick={() => {
                      setToolDeviceId(device.id);
                      setToolName(device.capabilities.find((name) => name !== "local_run_command") ?? "");
                      setToolPath("");
                      setToolResult("");
                      setToolError("");
                    }}
                  >
                    <span className={`ph-dot${device.online ? " ok" : ""}`} />
                    <span>
                      <strong>{device.name}</strong>
                      <span>{device.platform} · {device.online ? "在线" : "离线"}</span>
                    </span>
                  </button>
                ))}
              </div>
              {toolDevice && (
                <div className="ph-tool-panel">
                  <p className="ph-tool-workspace">{toolDevice.workspace || "未填写工作区"}</p>
                  {toolDevice.capabilities.includes("local_run_command") && (
                    <p className="ph-note warn">
                      命令执行已授权：只能通过 Agent 任务逐次审批，不会从这个快捷入口直接执行。
                    </p>
                  )}
                  {directTools.length === 0 ? (
                    <p className="ph-note warn">这台设备没有授权可直接调用的只读工具。</p>
                  ) : (
                    <form className="ph-form" onSubmit={invokeDeviceTool}>
                      <label>
                        本地工具
                        <select value={toolName} onChange={(event) => setToolName(event.target.value)}>
                          {directTools.map((capability) => (
                            <option key={capability} value={capability}>
                              {TOOL_LABELS[capability] ?? capability}
                            </option>
                          ))}
                        </select>
                      </label>
                      <label>
                        路径
                        <input
                          value={toolPath}
                          onChange={(event) => setToolPath(event.target.value)}
                          placeholder={toolName === "local_read_file" ? "文件路径，例如 package.json" : "留空表示工作区根目录"}
                          spellCheck={false}
                        />
                      </label>
                      <button className="ph-btn dark" type="submit" disabled={toolBusy || !toolDevice.online}>
                        {toolBusy ? "执行中…" : "执行"}
                      </button>
                      {toolError && <p className="ph-note danger">{toolError}</p>}
                      {toolResult && <pre className="ph-result">{toolResult}</pre>}
                    </form>
                  )}
                </div>
              )}
            </>
          )}
        </div>
      </div>
    )}

    {settingsOpen && (
      <div className="ph-overlay" onClick={() => setSettingsOpen(false)}>
        <div className="ph-sheet" onClick={(event) => event.stopPropagation()}>
          <div className="ph-grab" />
          <div className="ph-sheet-head">
            <div>
              <h3>设置</h3>
              <p>{user?.email}</p>
            </div>
            <button className="ph-round-btn small" type="button" onClick={() => setSettingsOpen(false)}>×</button>
          </div>
          <div className="ph-settings">
            <button type="button" onClick={() => { setSettingsOpen(false); void loadHome(); }}>刷新任务与设备</button>
            <button type="button" onClick={() => { setSettingsOpen(false); setDeviceOpen(true); }}>设备与本地工具</button>
            <button type="button" className="danger" onClick={logout}>退出登录</button>
          </div>
          <p className="ph-hint">手机只读调用受桌面端工作区限制；写操作需要在电脑前确认。</p>
        </div>
      </div>
    )}

    {approval && (
      <ApprovalSheet
        approval={approval}
        busy={deciding}
        error={approvalError}
        onClose={() => setApproval(null)}
        onDecide={(decision, reason) => void decideApproval(decision, reason)}
      />
    )}
  </main>
);
}

export type { PhoneConsoleModel };
