from functools import wraps


def register_job_metadata(jobs):
    # ComfyUI uses this reader for queue entries, history and workflow filters.
    read_metadata = jobs._extract_job_metadata

    @wraps(read_metadata)
    def read_studio_metadata(extra_data):
        created, workflow_id = read_metadata(extra_data)
        info = extra_data.get("extra_pnginfo", {})
        studio_id = info.get("studio_workflow_id")
        if isinstance(studio_id, str) and (
            workflow_id is None or info["workflow"].get("extra", {}).get("info", {}).get("name") == studio_id
        ):
            workflow_id = studio_id
        return created, workflow_id

    jobs._extract_job_metadata = read_studio_metadata
