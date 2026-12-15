"""Expose Studio's submitted graph through ComfyUI's native Open workflow action."""

from functools import wraps
from graphlib import TopologicalSorter
from itertools import chain


def node_id(key):
    return int(key) if key.isascii() and key.isdecimal() and str(int(key)) == key else key


def widget_values(schema, inputs):
    """Order controls as registered, including converted sockets and seed controls."""
    values = []
    for group in ("required", "optional"):
        for field, spec in schema.get(group, {}).items():
            kind = spec[0]
            options = spec[1] if len(spec) > 1 else {}
            if options.get("forceInput"):
                continue
            if isinstance(kind, (list, tuple)):
                default = kind[0] if kind else None
            elif kind in ("INT", "FLOAT", "STRING", "BOOLEAN", "COMBO", "COMFY_DYNAMICCOMBO_V3"):
                default = options.get("default")
            else:
                continue
            value = inputs.get(field, default)
            values.append(default if isinstance(value, list) else value)
            if kind == "COMFY_DYNAMICCOMBO_V3":
                selected = next((o for o in options.get("options", ()) if o["key"] == value), None)
                if selected:
                    prefix = field + "."
                    children = {k[len(prefix):]: v for k, v in inputs.items() if k.startswith(prefix)}
                    values.extend(widget_values(selected["inputs"], children))
            if options.get("control_after_generate", field in ("seed", "noise_seed")):
                values.append("fixed")
    return values


def editor_workflow(prompt, job_id, name, classes):
    """Build a v0.4 editor graph using the instance's registered output slots."""
    sorter = TopologicalSorter()
    nodes = {}
    links = []
    schemas = {}
    for key, data in prompt.items():
        kind = data["class_type"]
        cls = classes.get(kind)
        types = getattr(cls, "RETURN_TYPES", ())
        names = getattr(cls, "RETURN_NAMES", None) or types
        inputs = data["inputs"]
        if kind not in schemas:
            schemas[kind] = cls.INPUT_TYPES() if cls else {}
        widgets = {k: v for k, v in inputs.items() if not isinstance(v, list)}
        sorter.add(key, *(v[0] for v in inputs.values() if isinstance(v, list)))
        node = {
            "id": node_id(key), "type": kind, "mode": 0, "flags": {},
            "properties": {"Node name for S&R": kind},
            "inputs": [], "outputs": [
                {"name": label, "type": port, "links": []}
                for port, label in zip(types, names)
            ],
            "widgets_values_named": widgets,
            "widgets_values": widget_values(schemas[kind], inputs),
        }
        if title := data.get("_meta", {}).get("title"):
            node["title"] = title
        nodes[key] = node

    for key, data in prompt.items():
        target = nodes[key]
        for field, value in data["inputs"].items():
            if not isinstance(value, list):
                continue
            source_key, port = value
            source = nodes[source_key]
            if not isinstance(port, int) or not 0 <= port < len(source["outputs"]):
                raise ValueError(f"Unknown output slot on {source['type']}.")
            output = source["outputs"][port]
            link_id = len(links) + 1
            links.append([link_id, source["id"], port, target["id"], len(target["inputs"]), output["type"]])
            output["links"].append(link_id)
            target["inputs"].append({"name": field, "type": output["type"], "link": link_id})

    sorter.prepare()
    x = order = 0
    while sorter.is_active():
        layer = sorter.get_ready()
        y = 0
        for key in layer:
            node = nodes[key]
            rows = max(len(node["inputs"]), len(node["outputs"])) + len(node["widgets_values_named"])
            height = max(120, 80 + rows * 30)
            node.update(pos=[x, y], size=[340, height], order=order)
            order += 1
            y += height + 90
        sorter.done(*layer)
        x += 450

    return {
        "id": job_id, "version": 0.4, "revision": 0,
        "last_node_id": max((n["id"] for n in nodes.values() if isinstance(n["id"], int)), default=0),
        "last_link_id": len(links), "nodes": list(nodes.values()), "links": links,
        "extra": {"info": {"name": name}},
    }


def register_job_workflows(server, classes):
    def attach(body):
        info = body.get("extra_data", {}).get("extra_pnginfo", {})
        name = info.get("studio_workflow_id")
        if name and "workflow" not in info and body.get("prompt_id") and body.get("prompt"):
            info["workflow"] = editor_workflow(body["prompt"], body["prompt_id"], name, classes)
            body["workflow_metadata"] = {"workflow_id": body["prompt_id"]}
        return body

    server.PromptServer.instance.add_on_prompt_handler(attach)
    get_job = server.get_job

    @wraps(get_job)
    def detail(job_id, running, queued, history):
        job = get_job(job_id, running, queued, history)
        if not job:
            return job
        container = job.get("workflow", {})
        extra = container.get("extra_data", {})
        if extra.get("extra_pnginfo", {}).get("workflow"):
            return job
        if job_id in history:
            item = history[job_id]["prompt"]
        else:
            item = next((item for item in chain(running, queued) if item[1] == job_id), None)
        if item is None:
            return job
        info = item[3].get("extra_pnginfo", {})
        name = info.get("studio_workflow_id")
        if not name:
            return job
        workflow = info.get("workflow")
        if workflow is None:
            # A retained Studio prompt can still be opened from its execution graph.
            try:
                workflow = editor_workflow(item[2], job_id, name, classes)
            except (KeyError, ValueError):
                # A node package used by this task may have been removed.
                return job
        job["workflow"] = {
            **container,
            "prompt": item[2],
            "extra_data": {**extra, "extra_pnginfo": {**extra.get("extra_pnginfo", {}), "workflow": workflow}},
        }
        return job

    server.get_job = detail
