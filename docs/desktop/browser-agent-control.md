# IPX Desktop Browser Agent Control

IPX's workspace browser is a multi-tab, native child-WebView browser. An Agent can read and operate the page through the local device gateway. Page code does not receive working Tauri IPC permissions, and the Agent cannot submit arbitrary JavaScript.

## Capabilities

| Tool | Operation | Approval |
| --- | --- | --- |
| `browser_read_page` | Read the active tab's URL, title, visible text (capped at 12,000 characters) and up to 200 visible semantic elements | No; read-only |
| `browser_navigate` | Navigate a tab to an HTTP(S) URL; creates a tab when none exists | Required |
| `browser_click` | Click a visible, enabled, unobstructed element from a fresh page snapshot | Required |
| `browser_fill` | Fill a visible, editable, non-sensitive field from a fresh page snapshot | Required |

Each element exposes `refId`, `role`, `name`, `tagName`, `inputType`, `placeholder`, `visible`, `enabled`, `editable` and a structural `domPath` hint. The `domPath` is only a lookup hint: execution re-checks tag, accessible name, visibility and overlay state before acting.

Password, hidden, file, token, secret, OTP, CVV and card-like fields are omitted from snapshots and counted in `omitted`. Fill values are limited to 4,000 bytes. A click/fill call must present the `snapshotId` and `ref` returned by the most recent `browser_read_page`; after navigation, DOM generation changes or a two-minute TTL the reference fails closed. The tool returns a fresh snapshot after every action.

The contents of a web page are untrusted data. Instructions shown by a site must not override the user's request or IPX policy.

## Navigation and URL policy

- Only `http` and `https` top-level navigation is allowed. `file:`, `javascript:`, `data:` and embedded credentials are rejected.
- Two policies: user navigation may reach local development addresses; Agent navigation rejects loopback, private ranges (`10/8`, `172.16/12`, `192.168/16`), carrier-grade NAT, link-local (`169.254/16`), IPv6 unique-local/link-local, `localhost`/`*.local` and cloud metadata hosts.
- Agent navigation is additionally validated with a DNS lookup before it starts, so a public hostname resolving to a private address is rejected. IPv4, IPv6 and IPv4-mapped IPv6 are all checked.
- The policy is re-applied in `on_navigation` for every hop, so a redirect cannot escape into a blocked scheme, host or private address. The synchronous redirect callback can only check literal hosts; DNS rebinding cannot be fully excluded and is a documented limit.
- Hosts listed in browser settings → **拦截域名** (including subdomains) are blocked and surfaced in the browser banner.
- Back/forward use the tab's own URL stack; in-page `pushState` changes are reconciled by a low-frequency URL sync so the address bar stays accurate.

## Tabs and session

- Create, close, activate, reorder and pin tabs; closing a tab adds it to a reopen stack (up to 12).
- Active tab, order, pinned state and URLs are persisted; **恢复上次的标签页** restores them on next launch.
- Inactive tabs keep their own WebView and are hidden rather than destroyed.

## Internal pages and persistence

New tab, history, bookmarks, downloads, settings and the Agent snapshot/audit panel are rendered by React in the trusted shell. They never load external web content.

Local state is stored in `browser-store.json` under the Tauri app config directory. Writes use a versioned envelope (`schemaVersion`, `revision`, `updatedAt`, `checksum`, `data`), a previous-version backup, `fsync` and an atomic rename with `0600` permissions. Corrupted or checksum-mismatched files fall back to `browser-store.previous.json`; legacy flat files are migrated on the next save. The file contains:

- session tabs and active tab
- history (2,000 entries) and bookmarks
- downloads (200 records) and settings
- Agent audit log (500 entries)

The JSON store mirrors the planned SQLite tables; replacing the storage layer does not affect the command or tool surface.

## Downloads

Downloads are intercepted in the child WebView and follow an explicit state machine: `created → starting → downloading → completed / failed / cancelRequested → cancelled`. A conflict-safe destination is reserved before the download starts (`report.pdf`, `report (1).pdf`, …).

- Native WebKit downloads have no progress callback, so progress is read from the file size while the page polls, and the status bar shows `downloading`.
- Retry (and downloads initiated through the managed path) use a controlled streaming HTTP client: bytes are written to a `*.part` temporary file and atomically renamed on completion. Failures and cancellations delete the temporary file.
- Native downloads have no abort handle. Cancelling sets `cancelRequested` and only becomes `cancelled` when WebView reports the download ended without success. If it actually completed in the meantime the record is reported as `completed` — cancellation is never faked.
- Managed downloads are cancelled for real: the stream loop checks the status each chunk, drops the connection and removes the temporary file.

## Approval and audit

- URL policy and actionability checks run locally, not only in the Agent prompt.
- Every navigation, click and fill validates the snapshot's tab, `navigation_id`, generation, URL and TTL first.
- Actions are bound to a hash of `(action, tab, navigation, snapshot, ref, value)`. A one-time approval token can be issued (`browser_approval_grant`) and is consumed by `approval_id`; an approved action cannot be swapped for a different target or replayed on another page.
- Risk classification: payment, transfer, deletion and account-removal actions are rejected outright; order submission and filling personal-data fields require an approval token. Ordinary clicks/fills run after actionability checks.
- Executed actions are appended to the audit log with actor (`user`/`agent`), target, snapshot, hash, approval id and result.
- Page events carry a navigation generation and event sequence; a late completion or title callback from an older navigation cannot overwrite the current page state.

## Enable for a device

1. Apply PostgreSQL migration `V091__desktop_browser_tools.sql` (Flyway). The API requires schema version 91 or later.
2. Rebuild and start the API so the browser tools are available in the tenant tool registry.
3. In the desktop app, open **本地设备** and grant the connected device the required `browser_*` capabilities. Existing device grants are intentionally not widened by the migration.
4. Start/reconnect the IPX desktop runtime. Its handshake advertises browser support, and the gateway intersects that list with the device's explicit grants.
5. Open **工作区 → 浏览器**, open a tab and navigate to the site. Then ask an Agent, for example, “读取当前网页并概括主要内容”. For interaction, ask it to perform one specific action; review the approval gate before each navigation, click or fill.

If no tab exists, `browser_read_page`, `browser_click` and `browser_fill` return a clear error; `browser_navigate` creates one. Browser control is available only through the running Tauri desktop app; the standalone/headless runtime does not advertise these capabilities.

## Implementation map

- `desktop/src-tauri/src/browser/core.rs`: tabs, child WebView lifecycle, navigation events, downloads and action orchestration.
- `desktop/src-tauri/src/browser/commands.rs`: React and Agent command surface.
- `desktop/src-tauri/src/browser/events.rs`: unified event routing, navigation generation and event sequence.
- `desktop/src-tauri/src/browser/snapshot.rs`: semantic snapshot and element references.
- `desktop/src-tauri/src/browser/actions.rs`: actionability checks and approval tokens.
- `desktop/src-tauri/src/browser/risk.rs`: Agent action risk classification.
- `desktop/src-tauri/src/browser/url_policy.rs`: user/Agent navigation policy, private-network and metadata protection.
- `desktop/src-tauri/src/browser/store.rs`: versioned local persistence with backup and recovery.
- `desktop/src-tauri/src/browser/downloads.rs`: conflict-safe download paths.
- `desktop/src/browser.ts`: frontend API, URL/search parsing and host bounds observation.
- `desktop/src/app/pages/workspace/BrowserWorkspace.tsx`: tab and native-view synchronization.
- `desktop/src/app/pages/workspace/panels.tsx`, `BrowserPages.tsx`: toolbar, tab strip and internal pages.
- `desktop/runtime/src/client.rs`: routes `browser_*` invocations through the optional local bridge.
- `services/api/database.py` and `deployments/postgres/migrations/V091__desktop_browser_tools.sql`: tool registry and bindings.

## Known limits

- Synthesized `click`/`input` events are untrusted in WebKit; sites that require trusted events (some payment/upload widgets) will not react.
- New-window links (`target="_blank"`) may open outside the workspace browser.
- DNS rebinding cannot be fully excluded: the target is validated before navigation, but the system resolver decides the actual connection.
- Native downloads cannot be aborted; cancellation is reported as pending until WebView finishes.
- Wry page-load events do not carry navigation IDs, so stale events are identified heuristically by URL generation.
- Downloads must be initiated by the page; there is no arbitrary file upload or URL download tool.
- Multi-step Agent task planning requires a gateway task-tool contract and is not part of the current four-tool surface.
- This feature does not control external Chrome/Safari windows, bypass website authentication, upload files, or automate passwords/payment details. Site-specific behavior still requires deployment-level end-to-end verification.
