import { locale, t } from "./i18n.js";
import { app } from "../../scripts/app.js";
import { post, request } from "./client.js";
import { compareEntries, ModelLibrary, storageFolder } from "./library.js";
import { Transfers } from "./transfers.js";
import { transferList } from "./transfer-list.js";
import { openBatchLinks } from "./batch-links.js";
import { button, bytes, crumbs, directoryPath, directoryPicker, element, empty, field, formDialog, icon, locationChoices, notice } from "./components.js";

const pageLabels = { files: t("Model management"), transfers: t("Transfers"), settings: t("Access tokens") };
const pageIcons = { files: "Files", transfers: "ArrowDownToLine", settings: "KeyRound" };
const transfers = new Transfers(request, post);
const fileTypes = { directory: t("Folder"), file: t("File"), link: t("Linked file") };
const dateFormat = new Intl.DateTimeFormat(locale, { year: "numeric", month: "short", day: "numeric" });

class StudioManager {
  constructor(host) {
    this.host = host;
    host.classList.add("sm-host");
    this.page = "files";
    this.path = "";
    this.library = new ModelLibrary();
    this.version = 0;
    this.currentLocation = null;
    this.search = "";
    this.shell = element("section", "sm-theme sm-shell");
    this.shell.lang = locale;
    this.shell.setAttribute("aria-label", t("Model management"));
    this.shell.addEventListener("keydown", event => event.stopPropagation());
    this.nav = element("nav", "sm-nav");
    this.nav.setAttribute("aria-label", t("Model management navigation"));
    this.main = element("div", "sm-main");
    this.feedback = element("div", "sm-feedback");
    this.expand = button(t("Expand Manager"), "Maximize2", () => this.toggleExpanded(), "sm-quiet", true);
    const close = button(t("Close Manager"), "X", () => this.close(), "sm-quiet", true);
    const header = element("header", "sm-brand", element("span", "sm-brand-icon", icon("LibraryBig")), element("strong", "", "Studio Manager"), this.expand, close);
    this.shell.append(header, element("div", "sm-layout", this.nav, element("section", "sm-work", this.feedback, this.main)));
    host.replaceChildren(this.shell);
    this.initialize();
  }

  async initialize() {
    const version = ++this.version;
    this.main.replaceChildren(empty(t("Opening the model library…")));
    try {
      const { roots } = await request("/roots");
      if (version !== this.version) return;
      this.library = new ModelLibrary(roots);
      this.navigate(this.library.locations[0]?.id || "", "");
    } catch (err) {
      if (version === this.version) this.showError(err, () => this.initialize());
    }
  }

  toggleExpanded() {
    if (this.wide) return this.wide.close();
    const dialog = element("dialog", "sm-theme sm-wide");
    dialog.setAttribute("aria-label", t("Model management area"));
    document.body.append(dialog);
    dialog.append(this.shell);
    this.wide = dialog;
    this.setExpandButton(true);
    dialog.addEventListener("cancel", event => {
      event.preventDefault();
      this.close();
    });
    dialog.addEventListener("close", () => {
      if (this.wide !== dialog) return;
      this.wide = null;
      this.host.replaceChildren(this.shell);
      this.setExpandButton(false);
      dialog.remove();
      this.expand.focus();
    }, { once: true });
    dialog.showModal();
    this.expand.focus();
  }

  close() {
    app.extensionManager.sidebarTab.activeSidebarTabId = null;
  }

  setExpandButton(expanded) {
    const label = expanded ? t("Collapse Manager") : t("Expand Manager");
    this.expand.title = label;
    this.expand.setAttribute("aria-label", label);
    this.expand.replaceChildren(icon(expanded ? "Minimize2" : "Maximize2"));
  }

  destroy() {
    ++this.version;
    this.disposeTransfers?.();
    this.disposeTransfers = null;
    this.activeDialog?.close();
    if (this.wide) {
      this.wide.remove();
      this.wide = null;
    }
    this.shell.remove();
    this.host.classList.remove("sm-host");
  }

  renderNav() {
    const pages = element("div", "sm-pages");
    for (const [id, label] of Object.entries(pageLabels)) {
      const tab = button(label, pageIcons[id], () => {
        if (id === "files" && this.libraryFolder) {
          this.navigate(this.libraryFolder.locationId, this.libraryFolder.path);
        } else {
          this.showPage(id);
        }
      }, "sm-nav-item");
      if (this.page === id && (id !== "files" || this.currentLocation?.kind !== "shared")) {
        tab.setAttribute("aria-current", "page");
      }
      pages.append(tab);
    }
    this.nav.replaceChildren(pages);
    const { shared } = this.library;
    if (shared.length) {
      const choices = locationChoices(shared, this.page === "files" ? this.currentLocation?.id : null, id => this.navigate(id, ""));
      this.nav.append(element("section", "sm-locations", element("h3", "", t("Shared Source")), element("div", "sm-locations-list", choices)));
    }
  }

  navigate(locationId, path) {
    const location = this.library.location(locationId);
    this.currentLocation = location;
    this.path = path;
    if (location && location.kind !== "shared") this.libraryFolder = { locationId, path };
    this.search = "";
    this.showPage("files");
  }

  showPage(page) {
    this.page = page;
    this.disposeTransfers?.();
    this.disposeTransfers = null;
    const version = ++this.version;
    this.feedback.replaceChildren();
    this.renderNav();
    if (page === "files") this.showFiles(version);
    if (page === "transfers") this.showTransfers();
    if (page === "settings") this.showSettings(version);
  }

  showError(err, retry) {
    this.main.replaceChildren(notice(err.message, true), button(t("Retry"), "RefreshCw", retry, "sm-secondary"));
  }

  header(title, detail, tools) {
    const titleGroup = element("div", "sm-title-group", element("h2", "", title));
    if (detail) titleGroup.append(detail);
    const header = element("div", "sm-page-heading", titleGroup);
    if (tools) header.append(tools);
    return header;
  }

  async showFiles(version) {
    const location = this.currentLocation;
    if (!location) {
      this.main.replaceChildren(empty(t("No model folders available")));
      return;
    }
    const terms = element("input", "sm-input");
    terms.type = "search";
    terms.placeholder = t("Search in this folder");
    terms.setAttribute("aria-label", terms.placeholder);
    terms.value = this.search;
    const search = element("label", "sm-search", icon("Search"), terms);
    const actions = element("div", "sm-actions");
    const refresh = button(t("Refresh files"), "RefreshCw", () => this.showPage("files"), "sm-secondary", true);
    const listing = element("div", "sm-list", empty(t("Reading files…")));
    const count = element("span", "sm-item-count");
    this.main.replaceChildren(this.header(this.path.split("/").pop() || t(location.label), count, actions));
    if (this.path) this.main.append(crumbs(t(location.label), this.path, path => this.navigate(location.id, path)));
    const physicalPath = element("p", "sm-directory-path", directoryPath(location, this.path));
    const { managed } = this.library;
    if (location.kind !== "shared" && managed.length > 1) {
      const title = element("summary", "sm-source-toggle", icon("FolderOpen"), element("span", "", t("Change location")), icon("ChevronDown"));
      const options = locationChoices(managed, location.id, id => {
        this.navigate(id, "");
        this.main.querySelector(".sm-source-toggle")?.focus({ preventScroll: true });
      });
      const selector = element("details", "sm-file-locations", title, element("div", "sm-source-options", options));
      this.main.append(selector);
    }
    this.main.append(physicalPath);
    this.main.append(element("div", "sm-toolbar", search, refresh), listing);
    try {
      const { entries, writable } = await this.library.listFiles(location.id, this.path);
      if (version !== this.version) return;
      this.directoryWritable = writable;
      if (writable) {
        actions.append(button(t("New"), "FolderPlus", () => this.fileForm("mkdir"), "sm-secondary"));
      } else if (!location.children || this.path || !location.writable) {
        actions.append(element("span", "sm-readonly", icon("LockKeyhole"), t("Read-only")));
      }
      if (writable || this.library.canWrite) {
        actions.append(button(t("Upload"), "ArrowUp", () => this.fileForm("upload"), "sm-secondary"),
          button(t("Download"), "Download", () => this.fileForm("download"), "sm-primary"));
      }
      actions.append(button(t("Symbolic links"), "Link", () => {
        this.activeDialog = openBatchLinks(post, message => {
          this.showPage("files");
          this.feedback.replaceChildren(notice(message));
        });
      }, "sm-secondary"));
      entries.sort(compareEntries);
      const filter = () => {
        const query = this.search.trim().toLocaleLowerCase();
        const items = entries.filter(item => item.name.toLocaleLowerCase().includes(query));
        count.textContent = query ? t("{{count}} of {{total}} items", { count: items.length, total: entries.length }) : t("Items: {{count}}", { count: entries.length });
        if (!items.length) {
          listing.replaceChildren(empty(query ? t("No matching files found") : t("This folder is empty."), query ? "Search" : "FolderOpen"));
          return;
        }
        const labels = element("div", "sm-table-head", element("span", "", t("Name")), element("span", "sm-size", t("Size")), element("span", "sm-date", t("Modified")), element("span"));
        listing.replaceChildren(labels);
        let shown = 0;
        const more = button(t("Show more"), "ChevronDown", appendBatch, "sm-secondary sm-load-more");
        function appendBatch() {
          more.remove();
          const batch = items.slice(shown, shown + 150);
          listing.append(...batch.map(renderRow));
          shown += batch.length;
          if (shown < items.length) listing.append(more);
        }
        const renderRow = item => this.fileRow(item);
        appendBatch();
      };
      terms.addEventListener("input", () => { this.search = terms.value; filter(); });
      this.search = terms.value;
      filter();
    } catch (err) {
      if (version === this.version) listing.replaceChildren(notice(err.message, true));
    }
  }

  fileRow(entry) {
    const writable = entry.writable;
    const isDir = entry.kind === "directory";
    const isLink = entry.kind === "link";
    const canLink = (entry.kind === "file" || entry.linkable) && this.library.canWrite;
    let type = fileTypes[entry.kind];
    if (entry.broken) type = t("Broken link");
    const glyph = isDir ? "Folder" : isLink ? (entry.broken ? "Link2Off" : "Link") : "FileBox";
    const name = element("strong", "sm-filename", entry.name);
    const caption = element("small", "", type);
    if (isLink && entry.target) {
      caption.textContent += " · " + entry.target;
      caption.title = entry.target;
    }
    if (!isDir && Number.isFinite(entry.size)) caption.append(element("span", "sm-inline-size", " · " + bytes(entry.size)));
    const title = element(isDir ? "button" : "div", "sm-entry-name", element("span", "sm-entry-icon " + entry.kind, icon(glyph)), element("span", "sm-entry-text", name, caption));
    if (isDir) {
      title.type = "button";
      title.setAttribute("aria-label", t("Open {{name}}", { name: entry.name }));
      title.addEventListener("click", () => this.navigate(this.currentLocation.id, entry.path));
    }
    const size = element("span", "sm-size", isDir ? "—" : bytes(entry.size));
    const time = new Date(entry.mtime * 1000);
    const date = element("time", "sm-date", Number.isFinite(time.valueOf()) ? dateFormat.format(time) : "—");
    const actions = element("div", "sm-row-actions");
    const row = element("div", "sm-row");
    if (writable || canLink) {
      const toggle = button(t("Actions for {{name}}", { name: entry.name }), "Ellipsis", () => {
        const showing = actions.hidden;
        for (const other of this.main.querySelectorAll(".sm-row-actions:not([hidden])")) {
          other.hidden = true;
          other.previousElementSibling?.querySelector("[aria-expanded]")?.setAttribute("aria-expanded", "false");
        }
        actions.hidden = !showing;
        toggle.setAttribute("aria-expanded", String(showing));
      }, "sm-quiet", true);
      toggle.setAttribute("aria-expanded", "false");
      if (canLink) actions.append(button(t("Create link"), "Link", () => this.fileForm("link", entry), "sm-action"));
      if (writable) actions.append(button(t("Rename"), "Pencil", () => this.fileForm("rename", entry), "sm-action"),
        button(t("Move"), "FolderInput", () => this.fileForm("move", entry), "sm-action"), button(t("Delete"), "Trash2", () => this.fileForm("delete", entry), "sm-action sm-destructive"));
      row.append(title, size, date, toggle);
    } else {
      row.append(title, size, date);
    }
    actions.hidden = true;
    return element("div", "sm-row-group", row, actions);
  }

  fileForm(action, entry) {
    const titles = { mkdir: t("New"), rename: t("Rename"), move: t("Move"), delete: t("Delete"), link: t("Create link"), download: t("Download"), upload: t("Upload File") };
    const labels = { mkdir: t("Create"), rename: t("Save"), move: t("Move Here"), delete: t("Delete"), link: t("Create link"), download: t("Download"), upload: t("Upload") };
    const symbols = { mkdir: "FolderPlus", rename: "Check", move: "FolderInput", delete: "Trash2", link: "Link", download: "Download", upload: "ArrowUp" };
    const ui = formDialog(titles[action], labels[action], action === "delete", symbols[action]);
    this.activeDialog = ui.dialog;
    const path = this.path;
    const location = this.currentLocation;
    const nameActions = ["mkdir", "rename", "link", "download"];
    const nameLabel = action === "mkdir" ? t("Folder Name") : action === "download" ? t("Save as (optional)") : t("Name");
    const name = field(nameLabel, "text", entry?.name || "", action !== "download");
    const url = field(t("Model file URL"), "url", "", true);
    const upload = field(t("Select file"), "file", "", true);
    const transfer = action === "download" || action === "upload";
    const chooseFolder = transfer || action === "move" || action === "link";
    if (!transfer) {
      const source = [location.label, path, chooseFolder && entry.name].filter(Boolean).join(" / ");
      ui.body.append(element("p", "sm-hint", source));
    }
    if (action === "delete") {
      const question = entry.kind === "link"
        ? t("Remove the link “{{name}}”? The original file will be kept.", { name: entry.name })
        : t("Permanently delete “{{name}}”?", { name: entry.name });
      ui.body.append(element("p", "", question));
    }
    if (action === "download") {
      url.input.placeholder = "https://…";
      ui.body.append(url.node);
      name.input.placeholder = t("Use the file name from the link");
    }
    if (action === "upload") ui.body.append(upload.node);
    if (nameActions.includes(action)) ui.body.append(name.node);
    let picker;
    if (chooseFolder) {
      const writable = this.library.locations.filter(item => item.writable || (this.directoryWritable && item === location));
      const useCurrent = this.directoryWritable || (location.children && !path && location.writable);
      picker = directoryPicker(writable, useCurrent ? location.id : writable[0].id, useCurrent ? path : "",
        (id, folder) => this.library.listFiles(id, folder), ui.submit, { dropdown: transfer });
      const legend = transfer ? t("Destination") : action === "link" ? t("Link destination") : t("Move to");
      ui.body.append(element("fieldset", "sm-destination", element("legend", "", legend), picker.node));
    }
    ui.show(async () => {
      const choice = picker?.destination();
      const destination = choice && storageFolder(choice.location, choice.path);
      if (transfer) {
        if (action === "download") {
          await transfers.download(destination, name.input.value, url.input.value.trim());
        } else {
          transfers.upload(destination, upload.input.files[0]);
        }
        if (this.shell.isConnected) this.showPage("transfers");
        return;
      }
      const payload = storageFolder(location, entry?.path ?? path);
      if (nameActions.includes(action) && name.input.value) payload.name = name.input.value;
      if (destination) Object.assign(payload, { dest_root: destination.root, dest_path: destination.path });
      await post("/files/" + action, payload);
      this.showPage("files");
      const completed = { mkdir: t("Folder created"), rename: t("Name saved"), move: t("Moved file"), delete: t("Deleted"), link: t("Link created") };
      this.feedback.replaceChildren(notice(completed[action]));
    }, () => !picker || picker.isReady());
  }

  showTransfers() {
    const refresh = button(t("Refresh transfers"), "RefreshCw", () => this.showPage("transfers"), "sm-secondary", true);
    const list = transferList(transfers, {
      roots: this.library.roots,
      browse: () => this.showPage("files"),
      navigate: (id, path) => this.navigate(id, path),
      openDialog: dialog => { this.activeDialog = dialog; },
      feedback: this.feedback,
    });
    this.disposeTransfers = list.dispose;
    this.main.replaceChildren(this.header(pageLabels.transfers, list.total, refresh), list.container);
  }

  async showSettings(version) {
    this.main.replaceChildren(this.header(pageLabels.settings), empty(t("Loading settings…"), "KeyRound"));
    try {
      const saved = await request("/settings");
      if (version !== this.version) return;
      const form = element("form", "sm-settings");
      const edits = new Map();
      for (const [id, label] of [["huggingface", "Hugging Face"], ["modelscope", "ModelScope"]]) {
        const token = field(label + t("Access Keys"), "password");
        token.input.placeholder = saved[id] ? t("Enter a new key to replace") : t("Enter an access token");
        const status = element("small", "sm-hint", saved[id] ? t("Set") : t("Not set"));
        const action = element("div", "sm-setting-footer", status);
        token.input.addEventListener("input", () => {
          if (token.input.value) edits.set(id, token.input.value);
          else edits.delete(id);
          status.textContent = saved[id] ? t("Set") : t("Not set");
          save.disabled = !edits.size;
        });
        if (saved[id]) action.append(button(t("Remove token"), "X", () => {
          token.input.value = "";
          edits.set(id, "");
          status.textContent = t("Remove on save");
          save.disabled = false;
        }, "sm-action"));
        form.append(element("div", "sm-setting", token.node, action));
      }
      const save = element("button", "sm-button sm-primary", icon("Check"), t("Save settings"));
      save.type = "submit";
      save.disabled = true;
      form.append(save);
      form.addEventListener("submit", async event => {
        event.preventDefault();
        if (save.disabled) return;
        save.disabled = true;
        try {
          await post("/settings", Object.fromEntries(edits));
          if (version !== this.version) return;
          this.showPage("settings");
          this.feedback.replaceChildren(notice(t("Access token settings saved")));
        } catch (err) {
          if (version === this.version) this.feedback.replaceChildren(notice(err.message, true));
          save.disabled = false;
        }
      });
      this.main.replaceChildren(this.header(pageLabels.settings), element("p", "sm-settings-intro", t("When downloading a model that requires login, fill in the access key for the corresponding platform.")), form);
    } catch (err) {
      if (version === this.version) this.showError(err, () => this.showPage("settings"));
    }
  }
}

app.registerExtension({
  name: "ComfyUI.StudioManager",
  setup() {
    const sheet = element("link");
    sheet.rel = "stylesheet";
    sheet.href = new URL("./studio.css", import.meta.url).href;
    document.head.append(sheet);
    let manager;
    app.extensionManager.registerSidebarTab({
      id: "studio-manager",
      title: t("Model management"),
      tooltip: t("Studio Manager · Model management"),
      icon: "sm-sidebar-icon",
      type: "custom",
      render(host) {
        manager?.destroy();
        manager = new StudioManager(host);
      },
      destroy() {
        manager?.destroy();
        manager = null;
      },
    });
  },
});
