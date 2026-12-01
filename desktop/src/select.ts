/**
 * 原生 <select> 的渐进增强。
 *
 * macOS / Windows 的下拉弹层由系统绘制，CSS 改不了。这里拦截打开动作，
 * 用自绘列表替换弹层，同时保留原生 select 的 value、disabled、change 事件，
 * 现有页面与表单逻辑不需要改写。
 */

interface OpenMenu {
  select: HTMLSelectElement;
  menu: HTMLDivElement;
  active: number;
  observer: MutationObserver | null;
}

let openMenu: OpenMenu | null = null;
let nextMenuId = 0;

export function installSelectEnhancer(): void {
  if ((window as unknown as { __ipxSelects?: boolean }).__ipxSelects) return;
  (window as unknown as { __ipxSelects?: boolean }).__ipxSelects = true;

  mark(document);
  const observer = new MutationObserver((mutations) => {
    for (const mutation of mutations) {
      for (let index = 0; index < mutation.addedNodes.length; index += 1) {
        const node = mutation.addedNodes[index];
        if (!(node instanceof HTMLElement)) continue;
        if (node.matches("select")) node.classList.add("ipx-select");
        mark(node);
      }
    }
  });
  observer.observe(document.body, { childList: true, subtree: true });

  document.addEventListener(
    "mousedown",
    (event) => {
      const target = event.target as HTMLElement | null;
      if (!target) return;
      if (openMenu) {
        if (openMenu.menu.contains(target)) return;
        if (target === openMenu.select) {
          event.preventDefault();
          closeMenu();
          return;
        }
        closeMenu();
      }
      const select = resolveSelect(target);
      if (!select || select.multiple || select.size > 1 || select.disabled) return;
      event.preventDefault();
      open(select);
    },
    true,
  );

  document.addEventListener(
    "keydown",
    (event) => {
      if (openMenu) {
        const handled = handleMenuKey(event);
        if (handled) {
          event.preventDefault();
          event.stopPropagation();
        }
        return;
      }
      const select = (event.target as HTMLElement | null)?.closest?.(
        "select",
      ) as HTMLSelectElement | null;
      if (!select || select.disabled || select.multiple) return;
      if (event.key === "ArrowDown" || event.key === "ArrowUp" || event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        open(select);
      }
    },
    true,
  );

  window.addEventListener("resize", closeMenu);
  document.addEventListener(
    "scroll",
    (event) => {
      if (!openMenu) return;
      if (openMenu.menu.contains(event.target as Node)) return;
      closeMenu();
    },
    true,
  );
}

function mark(root: ParentNode): void {
  root.querySelectorAll<HTMLSelectElement>("select").forEach((select) => {
    select.classList.add("ipx-select");
  });
}

/**
 * 兼容 <label>字段名<select/></label> 的写法：点击标签文字也应打开自绘菜单，
 * 否则浏览器会把激活转给原生 select 并弹出系统菜单。
 */
function resolveSelect(target: HTMLElement): HTMLSelectElement | null {
  const direct = target.closest?.("select") as HTMLSelectElement | null;
  if (direct) return direct;
  const label = target.closest?.("label");
  if (!label) return null;
  const selects = label.querySelectorAll<HTMLSelectElement>("select");
  return selects.length === 1 ? selects[0] : null;
}

function open(select: HTMLSelectElement): void {
  closeMenu();
  const menu = document.createElement("div");
  menu.className = "ipx-select-menu";
  menu.id = `ipx-select-menu-${++nextMenuId}`;
  menu.setAttribute("role", "listbox");
  menu.tabIndex = -1;

  Array.from(select.options).forEach((option, index) => {
    const item = document.createElement("button");
    item.type = "button";
    item.className = "ipx-select-option";
    item.setAttribute("role", "option");
    item.dataset.index = String(index);
    item.disabled = option.disabled;

    const check = document.createElement("span");
    check.className = "ipx-select-check";
    check.innerHTML =
      '<svg viewBox="0 0 14 14" width="14" height="14" aria-hidden="true"><path d="M3 7.4 5.7 10 11 4.4" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>';

    const label = document.createElement("span");
    label.className = "ipx-select-label";
    label.textContent = option.label || option.textContent || "";

    item.append(check, label);
    item.addEventListener("click", () => choose(index));
    menu.append(item);
  });

  document.body.append(menu);
  position(menu, select);

  const selected = Array.from(select.options).findIndex((option) => option.selected);
  const fallback = Array.from(select.options).findIndex((option) => !option.disabled);
  const active = selected >= 0 ? selected : Math.max(fallback, 0);
  const observer = new MutationObserver(() => {
    if (!select.isConnected) closeMenu();
  });
  observer.observe(document.body, { childList: true, subtree: true });

  openMenu = { select, menu, active, observer };
  select.classList.add("is-open");
  select.setAttribute("aria-expanded", "true");
  select.setAttribute("aria-controls", menu.id);
  select.focus({ preventScroll: true });
  highlight(active);
}

function position(menu: HTMLDivElement, select: HTMLSelectElement): void {
  const rect = select.getBoundingClientRect();
  const margin = 8;
  const width = Math.min(Math.max(rect.width, 180), window.innerWidth - margin * 2);
  const height = menu.offsetHeight;
  const left = Math.min(Math.max(rect.left, margin), window.innerWidth - width - margin);
  let top = rect.bottom + 6;
  if (top + height > window.innerHeight - margin) {
    top = Math.max(margin, rect.top - height - 6);
  }
  menu.style.width = `${width}px`;
  menu.style.left = `${left}px`;
  menu.style.top = `${top}px`;
}

function handleMenuKey(event: KeyboardEvent): boolean {
  if (!openMenu) return false;
  switch (event.key) {
    case "ArrowDown":
      move(1);
      return true;
    case "ArrowUp":
      move(-1);
      return true;
    case "Home":
      highlight(firstEnabled());
      return true;
    case "End":
      highlight(lastEnabled());
      return true;
    case "Enter":
    case " ": {
      choose(openMenu.active);
      return true;
    }
    case "Escape":
      closeMenu();
      return true;
    case "Tab":
      closeMenu();
      return false;
    default:
      return false;
  }
}

function move(direction: 1 | -1): void {
  if (!openMenu) return;
  const options = openMenu.select.options;
  let index = openMenu.active;
  for (let step = 0; step < options.length; step += 1) {
    index = (index + direction + options.length) % options.length;
    if (!options[index]?.disabled) {
      highlight(index);
      return;
    }
  }
}

function firstEnabled(): number {
  if (!openMenu) return 0;
  const options = openMenu.select.options;
  for (let index = 0; index < options.length; index += 1) {
    if (!options[index].disabled) return index;
  }
  return 0;
}

function lastEnabled(): number {
  if (!openMenu) return 0;
  const options = openMenu.select.options;
  for (let index = options.length - 1; index >= 0; index -= 1) {
    if (!options[index].disabled) return index;
  }
  return 0;
}

function highlight(index: number): void {
  if (!openMenu) return;
  openMenu.active = index;
  const items = openMenu.menu.querySelectorAll<HTMLButtonElement>(".ipx-select-option");
  items.forEach((item, itemIndex) => {
    const selected = itemIndex === index;
    item.classList.toggle("is-active", selected);
    item.setAttribute("aria-selected", String(selected));
    if (selected) item.scrollIntoView({ block: "nearest" });
  });
}

function choose(index: number): void {
  if (!openMenu) return;
  const { select } = openMenu;
  const option = select.options[index];
  if (!option || option.disabled) return;
  const changed = select.value !== option.value;
  closeMenu();
  if (!changed) {
    select.focus({ preventScroll: true });
    return;
  }
  select.value = option.value;
  select.dispatchEvent(new Event("input", { bubbles: true }));
  select.dispatchEvent(new Event("change", { bubbles: true }));
  select.focus({ preventScroll: true });
}

function closeMenu(): void {
  if (!openMenu) return;
  openMenu.observer?.disconnect();
  openMenu.select.classList.remove("is-open");
  openMenu.select.removeAttribute("aria-expanded");
  openMenu.select.removeAttribute("aria-controls");
  openMenu.menu.remove();
  openMenu = null;
}
