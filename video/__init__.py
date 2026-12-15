"""Studio video nodes."""
# ruff: noqa: N999 -- ComfyUI loads the parent package by its distribution name.

from .h3_edit import H3Edit
from .h3_video import H3Clip, H3Finish, H3Guides, H3Transition

NODE_CLASS_MAPPINGS = {
    "StudioH3Clip": H3Clip,
    "StudioH3Transition": H3Transition,
    "StudioH3Guides": H3Guides,
    "StudioH3Finish": H3Finish,
    "StudioH3Remake": H3Edit,
}
