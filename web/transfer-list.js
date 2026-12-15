import { localizeMessage, t } from "./i18n.js";
import { button, bytes, element, empty, formDialog, icon, notice } from "./components.js";

const kinds = { download: t("Download"), install: t("Model installation"), upload: t("Upload") };
const icons = { download: "Download", install: "FileBox", upload: "ArrowUp" };
const stages = {
  download: t("Downloading"), upload: t("Uploading"), extract: t("Extracting"),
  install: t("Installing"), publish: t("Saving"),
};
const statuses = {
  queued: t("Waiting"), stopping: t("Stopping"), stopped: t("Stopped"),
  completed: t("Completed"), failed: t("Failed"),
};
const providers = { huggingface: "Hugging Face", modelscope: "ModelScope", http: t("Web link") };

function showProgress(row, task) {
  const moving = task.phase === "download" || task.phase === "upload";
  const resumable = task.status === "stopped" && task.actions.includes("retry");
  const active = task.status === "running" || task.status === "stopping";
  if (!active && !(resumable && task.received)) return;
  const progress = element("progress");
  progress.setAttribute("aria-label", t("Progress for {{name}}", { name: task.name }));
  if (active || task.total > 0) row.append(progress);
  if (!moving) return;
  const detail = element("small", "sm-hint sm-transfer-size");
  row.append(detail);
  return ({ received, total }) => {
    detail.textContent = bytes(received);
    if (total > 0) {
      progress.max = total;
      progress.value = received;
      const percent = Math.min(100, Math.floor(100 * received / total));
      detail.append(" / " + bytes(total), element("span", "", percent + "%"));
    } else {
      progress.removeAttribute("value");
    }
  };
}

function removeMessage(task) {
  const name = { name: task.name };
  if (task.kind === "download" && task.status !== "completed") {
    return t("Delete the download for “{{name}}”? Any partial file will be removed.", name);
  }
  return t("Remove the record for “{{name}}”? Saved files will be kept.", name);
}

export function transferList(transfers, { roots, browse, navigate, openDialog, feedback }) {
  const total = element("span", "sm-item-count");
  const rows = element("div", "sm-tasks", empty(t("Loading transfers…"), "Download"));
  const connection = element("div", "sm-transfer-connection");
  const container = element("div", "", connection, rows);

  function taskRow(task) {
    const root = roots.find(item => item.id === task.root);
    const folder = [root?.group && root.label, task.path].filter(Boolean).join("/");
    const location = [root?.group?.label || (root && t(root.label)), folder].filter(Boolean).join(" / ");
    const details = [kinds[task.kind], providers[task.provider], location].filter(Boolean).join(" · ");
    const label = task.status === "running" ? stages[task.phase] : statuses[task.status];
    const status = element("span", "sm-status " + task.status, label);
    const title = element("div", "sm-task-title", element("span", "sm-entry-icon file", icon(icons[task.kind])), element("strong", "", task.name), status);
    const row = element("div", "sm-task", title, element("p", "sm-hint", details));
    row.dataset.taskId = task.id;
    const updateProgress = showProgress(row, task);
    if (task.status === "failed" && task.error) row.append(element("p", "sm-task-error", localizeMessage(task.error)));

    const actions = element("div", "sm-actions");
    const change = async action => {
      for (const control of actions.children) control.disabled = true;
      feedback.replaceChildren();
      try {
        const result = await transfers.change(task, action);
        if (container.isConnected && result?.storage_cleaned === false) {
          feedback.replaceChildren(notice(t("The task record has been deleted. The storage location is not currently available and the temporary file cannot be cleaned."), true));
        }
      } catch (err) {
        for (const control of actions.children) control.disabled = false;
        if (action === "discard") throw err;
        if (container.isConnected) feedback.replaceChildren(notice(err.message, true));
      }
    };
    if (task.actions.includes("stop")) {
      const stop = task.kind === "upload" ? t("Cancel upload") : task.kind === "install" ? t("Stop installation") : t("Stop download");
      actions.append(button(stop, "Square", () => change("stop"), "sm-secondary"));
    }
    if (task.actions.includes("retry")) {
      const resume = task.status === "stopped";
      actions.append(button(resume ? t("Resume download") : t("Retry"), resume ? "Play" : "RefreshCw", () => change("retry"), "sm-secondary"));
    }
    if (task.status === "completed" && root) {
      actions.append(button(t("Open folder"), "FolderOpen", () => navigate(root.group?.path || root.id, folder), "sm-secondary"));
    }
    if (task.actions.includes("discard")) {
      const remove = task.kind === "download" && task.status !== "completed" ? t("Delete download") : t("Remove record");
      actions.append(button(remove, "Trash2", () => {
        const ui = formDialog(remove, t("Delete"), true);
        openDialog(ui.dialog);
        ui.body.append(element("p", "", removeMessage(task)));
        ui.show(() => change("discard"));
      }, "sm-action sm-destructive"));
    }
    if (actions.childElementCount) row.append(actions);
    return { row, updateProgress, actions };
  }

  let views = new Map();
  const dispose = transfers.watch(tasks => {
    connection.replaceChildren();
    const focused = document.activeElement;
    const focusedId = rows.contains(focused) ? focused.closest(".sm-task")?.dataset.taskId : null;
    total.textContent = t("Items: {{count}}", { count: tasks.length });
    // Keep the current controls and animations mounted between progress ticks.
    const next = new Map();
    tasks.forEach((task, index) => {
      const key = JSON.stringify([task.id, task.local, task.status, task.phase, task.actions, task.error]);
      const view = views.get(key) || taskRow(task);
      next.set(key, view);
      view.updateProgress?.(task);
      for (const control of view.actions.children) control.disabled = transfers.pending.has(task.id);
      const before = rows.children[index];
      if (before !== view.row) rows.insertBefore(view.row, before || null);
    });
    while (rows.childElementCount > tasks.length) rows.lastChild.remove();
    views = next;
    if (focusedId && document.activeElement !== focused) {
      const row = [...rows.children].find(node => node.dataset.taskId === focusedId);
      const controls = [...(row?.querySelectorAll("button:enabled") || [])];
      (controls.find(node => node.textContent === focused.textContent) || controls[0])?.focus({ preventScroll: true });
    }
    if (!tasks.length) rows.append(empty(t("No transfers yet"), "Download"), button(t("Browse folders"), "FolderOpen", browse, "sm-secondary"));
  }, err => {
    connection.replaceChildren(notice(err.message, true));
    rows.querySelector(".sm-empty")?.remove();
  });
  return { container, total, dispose };
}
