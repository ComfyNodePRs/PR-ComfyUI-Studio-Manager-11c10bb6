import { t } from "./i18n.js";
const svgNamespace = "http://www.w3.org/2000/svg";
const iconFile = new URL("./icons.svg", import.meta.url).href;
let pickerId = 0;

export function element(tag, className = "", ...children) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  node.append(...children);
  return node;
}

export function icon(name) {
  const node = document.createElementNS(svgNamespace, "svg");
  const use = document.createElementNS(svgNamespace, "use");
  use.setAttribute("href", iconFile + "#" + name);
  node.setAttribute("aria-hidden", "true");
  node.setAttribute("class", "sm-icon");
  node.append(use);
  return node;
}

export function button(label, symbol, action, style = "", iconOnly = false) {
  const node = element("button", "sm-button " + style);
  node.type = "button";
  if (symbol) node.append(icon(symbol));
  if (iconOnly) {
    node.title = label;
    node.setAttribute("aria-label", label);
    node.classList.add("sm-icon-only");
  } else {
    node.append(element("span", "", label));
  }
  node.addEventListener("click", action);
  return node;
}

export function field(label, type = "text", value = "", required = false) {
  const input = element("input", "sm-input");
  input.type = type;
  input.value = value;
  input.required = required;
  input.autocomplete = type === "password" ? "new-password" : "off";
  return { node: element("label", "sm-field", element("span", "", label), input), input };
}

export function bytes(value) {
  if (!Number.isFinite(value) || value < 0) return "—";
  const units = ["B", "KB", "MB", "GB", "TB"];
  let size = value;
  let unit = 0;
  while (size >= 1024 && unit < units.length - 1) {
    size /= 1024;
    unit++;
  }
  return size.toLocaleString("zh-CN", { maximumFractionDigits: unit ? 1 : 0 }) + " " + units[unit];
}

export function notice(message, error = false) {
  const node = element("div", "sm-notice" + (error ? " sm-error" : ""), icon(error ? "CircleAlert" : "Check"), message);
  node.setAttribute("role", error ? "alert" : "status");
  return node;
}

export function empty(message, symbol = "FolderOpen") {
  return element("div", "sm-empty", icon(symbol), element("span", "", message));
}

export function crumbs(label, path, navigate) {
  const nav = element("nav", "sm-crumbs");
  nav.setAttribute("aria-label", t("Folder Path"));
  const parts = path.split("/").filter(Boolean);
  nav.append(button(label, "HardDrive", () => navigate(""), "sm-crumb"));
  parts.forEach((part, i) => {
    nav.append(icon("ChevronRight"), button(part, null, () => navigate(parts.slice(0, i + 1).join("/")), "sm-crumb"));
  });
  nav.lastElementChild.setAttribute("aria-current", "location");
  return nav;
}

export function directoryPath(root, path) {
  if (!path) return root.path;
  const separator = root.path.includes("\\") ? "\\" : "/";
  return root.path.replace(/[\\/]$/, "") + separator + path.split("/").join(separator);
}

export function locationChoices(locations, selected, pick, picker = false) {
  const choices = document.createDocumentFragment();
  for (const location of locations) {
    const symbol = location.writable ? "HardDrive" : "LibraryBig";
    const choice = button(t(location.label), symbol, () => pick(location.id), picker ? "sm-choice" : "sm-location");
    choice.title = location.path + (location.writable ? "" : t("(read-only)"));
    if (!location.writable) choice.append(icon("LockKeyhole"));
    if (picker) {
      choice.setAttribute("aria-pressed", String(location.id === selected));
      if (location.id === selected) choice.append(icon("Check"));
    } else if (location.id === selected) choice.setAttribute("aria-current", "location");
    choices.append(choice);
  }
  return choices;
}

// Keep edits mounted until the server accepts them, so a failed request can be corrected in place.
export function formDialog(title, submitLabel, danger = false, submitIcon = danger ? "Trash2" : "Check") {
  const dialog = element("dialog", "sm-theme sm-dialog");
  dialog.setAttribute("aria-label", title);
  const close = button(t("Close"), "X", () => dialog.close(), "sm-quiet", true);
  const heading = element("header", "sm-dialog-heading", element("h2", "", title), close);
  const body = element("div", "sm-form-body");
  const feedback = element("div");
  const cancel = button(t("Cancel"), "X", () => dialog.close(), "sm-secondary");
  const submitText = element("span", "", submitLabel);
  const submit = element("button", "sm-button " + (danger ? "sm-danger" : "sm-primary"), icon(submitIcon), submitText);
  submit.type = "submit";
  const form = element("form", "", heading, body, feedback, element("footer", "sm-footer", cancel, submit));
  dialog.append(form);
  dialog.addEventListener("keydown", event => event.stopPropagation());
  dialog.addEventListener("close", () => dialog.remove(), { once: true });
  document.body.append(dialog);
  let pending = false;
  dialog.addEventListener("cancel", event => { if (pending) event.preventDefault(); });
  return {
    dialog, body, submit, submitText,
    show(onSubmit, canSubmit = () => true) {
      form.addEventListener("submit", async event => {
        event.preventDefault();
        if (pending || submit.disabled || !canSubmit()) return;
        pending = true;
        body.inert = true;
        submit.disabled = cancel.disabled = close.disabled = true;
        feedback.replaceChildren();
        try {
          await onSubmit();
          dialog.close();
        } catch (err) {
          feedback.replaceChildren(notice(err.message, true));
        } finally {
          pending = false;
          body.inert = false;
          submit.disabled = !canSubmit();
          cancel.disabled = close.disabled = false;
        }
      });
      dialog.showModal();
      (body.querySelector("input, textarea") || cancel).focus();
    },
  };
}

export function directoryPicker(roots, initialRoot, initialPath, listFiles, submit, { dropdown = false } = {}) {
  let root = initialRoot;
  let path = initialPath;
  let version = 0;
  let dirs = [];
  let verified = false;
  const rootList = element("div", "sm-root-choices");
  const folderList = element("div", "sm-picker-list");
  const location = element("div");
  const realPath = element("p", "sm-directory-path");
  const feedback = element("div");
  const container = element("div", "sm-picker");
  const panel = element("div", "sm-picker");
  let search, trigger, selection, done;
  let outsideEvents;

  function collapse(restoreFocus = true) {
    if (!dropdown) return;
    panel.hidden = true;
    trigger.setAttribute("aria-expanded", "false");
    outsideEvents?.abort();
    if (restoreFocus) trigger.focus();
  }

  function expand(focusSearch = true) {
    panel.hidden = false;
    trigger.setAttribute("aria-expanded", "true");
    renderChoices();
    if (focusSearch) search.focus();
    outsideEvents = new AbortController();
    const dialog = container.closest("dialog");
    dialog.addEventListener("click", event => {
      if (!event.composedPath().includes(container)) collapse(false);
    }, { signal: outsideEvents.signal });
    dialog.addEventListener("close", () => collapse(false), { signal: outsideEvents.signal, once: true });
  }

  if (dropdown) {
    selection = element("span", "sm-picker-value");
    trigger = element("button", "sm-button sm-picker-trigger", icon("Folder"), selection, icon("ChevronDown"));
    trigger.type = "button";
    trigger.setAttribute("aria-label", t("Choose destination"));
    trigger.setAttribute("aria-expanded", "false");
    trigger.setAttribute("aria-haspopup", "dialog");
    panel.id = "sm-folder-menu-" + ++pickerId;
    realPath.id = panel.id + "-path";
    trigger.setAttribute("aria-controls", panel.id);
    trigger.setAttribute("aria-describedby", realPath.id);
    trigger.addEventListener("click", () => panel.hidden ? expand() : collapse());
    search = element("input", "sm-input");
    search.type = "search";
    search.placeholder = t("Search location or folder");
    search.setAttribute("aria-label", search.placeholder);
    search.addEventListener("input", renderChoices);
    search.addEventListener("keydown", event => {
      if (event.isComposing || !["Enter", "ArrowDown"].includes(event.key)) return;
      event.preventDefault();
      const first = [...panel.querySelectorAll(".sm-choice, .sm-directory-choice")].find(option => option.getClientRects().length);
      first?.focus();
    });
    panel.addEventListener("keydown", event => {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
        collapse();
      } else if (event.key === "Tab") {
        setTimeout(() => {
          if (!container.contains(document.activeElement)) collapse(false);
        }, 0);
      } else if (["ArrowDown", "ArrowUp"].includes(event.key) && event.target.matches(".sm-choice, .sm-directory-choice")) {
        event.preventDefault();
        const items = [...panel.querySelectorAll(".sm-choice, .sm-directory-choice")].filter(option => option.getClientRects().length);
        const next = items.indexOf(event.target) + (event.key === "ArrowDown" ? 1 : -1);
        (items[next] || (next < 0 ? search : done)).focus();
      }
    });
    panel.hidden = true;
    panel.setAttribute("role", "dialog");
    panel.setAttribute("aria-label", t("Save Location List"));
    panel.classList.add("sm-picker-panel");
    rootList.classList.add("sm-picker-roots");
    done = button(t("Choose this location"), "Check", () => collapse(), "sm-action sm-picker-done");
    panel.append(search, rootList, location, folderList, done);
    container.append(trigger, realPath, feedback, panel);
  } else {
    panel.append(rootList, location, realPath, feedback, folderList);
    container.append(panel);
  }

  function renderChoices() {
    const query = search?.value.trim().toLocaleLowerCase() || "";
    const options = roots.filter(item => (item.label + " " + item.path).toLocaleLowerCase().includes(query));
    rootList.replaceChildren(locationChoices(options, root, id => load(id, ""), true));
    if (dropdown) {
      const current = rootList.querySelector('[aria-pressed="true"]');
      if (query) rootList.scrollTop = 0;
      else if (current && !panel.hidden) {
        rootList.scrollTop = current.offsetTop - (rootList.clientHeight - current.offsetHeight) / 2;
      }
    }
    if (!dirs && !query) return;
    const matches = new Map();
    function addFolder(location, folder, label) {
      const absolute = directoryPath(location, folder);
      const displayPath = [t(location.label), ...folder.split("/")].join(" / ");
      if (matches.has(absolute) || !(displayPath + " " + absolute).toLocaleLowerCase().includes(query)) return;
      const choice = button(label, "Folder", () => load(location.id, folder), "sm-directory-choice");
      choice.title = absolute;
      choice.append(icon("ChevronRight"));
      matches.set(absolute, choice);
    }
    const current = roots.find(item => item.id === root);
    for (const dir of dirs || []) addFolder(current, dir.path, dir.name);
    if (query) {
      for (const location of roots) {
        for (const child of location.children || []) {
          if (child.writable) addFolder(location, child.label, location.label + " / " + child.label);
        }
      }
    }
    folderList.replaceChildren(...matches.values());
    if (!matches.size) folderList.append(element("p", "sm-hint", query ? t("No matching folder") : t("There's no subfolder here.")));
  }

  async function load(id, folder) {
    root = id;
    path = folder;
    const request = ++version;
    verified = false;
    dirs = null;
    if (search) search.value = "";
    submit.disabled = true;
    if (done) done.disabled = true;
    feedback.replaceChildren();
    const selected = roots.find(item => item.id === root);
    location.replaceChildren(crumbs(t(selected.label), path, folder => load(root, folder)));
    realPath.textContent = directoryPath(selected, path);
    if (selection) {
      selection.textContent = [t(selected.label), path].filter(Boolean).join(" / ");
      trigger.title = realPath.textContent;
      // The chosen folder may contain more subfolders. Keep keyboard focus inside the picker.
      if (!panel.hidden) search.focus();
    }
    renderChoices();
    folderList.replaceChildren(empty(t("Reading folders…")));
    try {
      const { entries, writable } = await listFiles(root, path);
      if (request !== version) return;
      dirs = entries.filter(item => item.kind === "directory");
      renderChoices();
      const groupRoot = selected.children && !path;
      verified = writable && !groupRoot;
      submit.disabled = !verified;
      if (done) done.disabled = !verified;
      if (!verified) {
        feedback.append(element("p", "sm-hint", groupRoot ? t("Select a category folder.") : t("This folder is read-only, and please select another location.")));
      }
    } catch (err) {
      if (request === version) {
        folderList.replaceChildren();
        feedback.replaceChildren(notice(err.message, true), button(t("Reload"), "RefreshCw", () => load(root, path), "sm-secondary"));
      }
    }
  }
  load(root, path);
  if (dropdown && !path && roots.find(item => item.id === root).children) {
    // The caller mounts the picker and opens its dialog in this turn.
    queueMicrotask(() => { if (container.closest("dialog")?.open) expand(false); });
  }
  return { node: container, isReady: () => verified, destination: () => ({ location: roots.find(item => item.id === root), path }) };
}
