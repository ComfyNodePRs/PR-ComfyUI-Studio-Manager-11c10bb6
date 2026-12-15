// Uploads live as long as the page, even when ComfyUI unmounts the sidebar.
// A local row covers the time before the instance accepts a file, and errors
// such as a rejected destination for which the instance has no task record.
export class Transfers {
  constructor(request, post) {
    this.request = request;
    this.post = post;
    this.uploads = new Map();
    this.pending = new Set();
    this.events = new EventTarget();
  }

  download(destination, name, url) {
    return this.post("/transfers", { ...destination, kind: "download", name, url });
  }

  upload(destination, file) {
    // getRandomValues works on instances reached over plain HTTP too.
    const id = Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, "0")).join("");
    const params = { ...destination, id, kind: "upload", name: file.name };
    const controller = new AbortController();
    const task = { ...params, local: true, phase: "upload", status: "running", received: 0, total: file.size, actions: ["stop"] };
    this.uploads.set(id, { task, controller });
    this.events.dispatchEvent(new Event("change"));
    this.request("/transfers?" + new URLSearchParams(params), {
      method: "POST", headers: { "Content-Type": "application/octet-stream" },
      body: file, signal: controller.signal,
    }).then(() => {
      this.uploads.delete(id);
    }, error => {
      if (!this.uploads.has(id)) return;
      const status = controller.signal.aborted ? "stopped" : "failed";
      this.uploads.set(id, { task: { ...task, status, error: error.message, actions: ["discard"] } });
    }).finally(() => this.events.dispatchEvent(new Event("change")));
  }

  async change(task, action) {
    const { id } = task;
    if (this.pending.has(id)) return;
    this.pending.add(id);
    try {
      const upload = this.uploads.get(id);
      if (task.local) {
        if (action === "stop") upload?.controller?.abort();
        if (action === "discard") this.uploads.delete(id);
        return;
      }
      const result = await this.post("/transfers/" + encodeURIComponent(id) + "/" + action);
      if (action === "stop" && ["stopping", "stopped"].includes(result.task.status)) upload?.controller?.abort();
      if (action === "discard") this.uploads.delete(id);
      return result;
    } finally {
      this.pending.delete(id);
      this.events.dispatchEvent(new Event("change"));
    }
  }

  watch(render, reportError) {
    let timer, current;
    let last = [];
    const merged = (fresh = false) => {
      const remote = new Map(last.map(task => [task.id, task]));
      const local = [];
      for (const [id, upload] of this.uploads) {
        if (fresh && remote.has(id)) {
          if (upload.controller) upload.task = remote.get(id);
          else this.uploads.delete(id);
        } else {
          // A stale server response must not hide a failed local request.
          remote.delete(id);
          local.push(upload.task);
        }
      }
      return [...local.reverse(), ...remote.values()];
    };
    const refresh = async () => {
      clearTimeout(timer);
      current?.abort();
      current = new AbortController();
      const { signal } = current;
      let result;
      try {
        result = await this.request("/transfers", { signal });
      } catch (error) {
        if (signal.aborted) return;
        render(merged());
        reportError(error);
        timer = setTimeout(refresh, 4000);
        return;
      }
      if (signal.aborted) return;
      last = result.tasks;
      const tasks = merged(true);
      render(tasks);
      // Pick up new installs from the workspace even when this list is idle.
      const busy = tasks.some(task => ["running", "queued", "stopping"].includes(task.status));
      timer = setTimeout(refresh, busy ? 1200 : 10000);
    };
    this.events.addEventListener("change", refresh);
    if (this.uploads.size) render(merged());
    refresh();
    return () => {
      this.events.removeEventListener("change", refresh);
      clearTimeout(timer);
      current.abort();
    };
  }
}
