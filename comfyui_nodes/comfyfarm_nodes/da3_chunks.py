"""ComfyFarm DA3 Head Chunks: Depth Anything 3's depth head, a few frames at a time.

In multi-view mode Run Depth Anything 3 sends every frame of a shot through DA3 in one pass.
Its backbone has to: every frame attends to every other, which is what makes the depth one
scale for the whole shot and solves the camera. Its depth head (DPT or DualDPT) doesn't: it
turns each frame's features into that frame's depth on its own, but at ComfyUI's 0.46.4 it does
all of them at once, scaling each up to the output size, so its memory grows with the frames.
153 frames at 504 fit in the 5090's 32 GB and not in the 3090's 24 (decision 0078).

This node takes the DA3 model and gives it back with its head working `frames_at_once`
frames at a time: the same per-frame work, joined back in order, so the result is the same.
The backbone and the camera still see the whole shot. The head is patched on the model
ComfyUI keeps loaded (its forward, so Run Depth Anything 3's isinstance checks still hold),
which every DA3 run after it also gets: mono mode is one frame a call, so it is unchanged."""


def chunked_head(original, frames_at_once: int, cat=None):
    """A head forward that runs `original` on frames_at_once frames of the views axis at a
    time and joins each output back along it. feats: [(features (B, S, N, C), *rest), ...],
    every output (B, S, ...). `cat`: how to join (torch.cat, or numpy's for the tests)."""
    def forward(feats, H, W, patch_start_idx=0, **kwargs):
        views = feats[0][0].shape[1]
        if views <= frames_at_once:
            return original(feats, H=H, W=W, patch_start_idx=patch_start_idx, **kwargs)
        join = cat
        if join is None:
            import torch
            join = torch.cat
        parts: dict = {}
        for start in range(0, views, frames_at_once):
            sub = [(f[0][:, start:start + frames_at_once], *f[1:]) for f in feats]
            for key, value in original(sub, H=H, W=W, patch_start_idx=patch_start_idx, **kwargs).items():
                parts.setdefault(key, []).append(value)
        return {key: join(values, dim=1) for key, values in parts.items()}
    forward.comfyfarm_chunks = frames_at_once
    return forward


def patch_head(head, frames_at_once: int, cat=None) -> None:
    """Make `head` (a DPT or DualDPT module) work frames_at_once frames at a time; patched again
    only to change the number, always around its own forward."""
    original = getattr(head, "_comfyfarm_original_forward", None)
    if original is None:
        original = head.forward
        head._comfyfarm_original_forward = original
    head.forward = chunked_head(original, int(frames_at_once), cat)


class ComfyFarmDA3HeadChunks:
    """Depth Anything 3's depth head, a few frames at a time: multi-view mode on a long shot in
    less GPU memory, with the same result."""

    @classmethod
    def INPUT_TYPES(cls):
        return {
            "required": {
                "da3_model": ("DA3_MODEL",),
                "frames_at_once": ("INT", {
                    "default": 8, "min": 1, "max": 256, "step": 1,
                    "tooltip": "How many frames the depth head turns into depth together. The backbone and "
                               "the camera still see every frame."}),
            },
        }

    RETURN_TYPES = ("DA3_MODEL",)
    RETURN_NAMES = ("da3_model",)
    FUNCTION = "patch"
    CATEGORY = "ComfyFarm"
    DESCRIPTION = __doc__

    def patch(self, da3_model, frames_at_once=8):
        patch_head(da3_model.model.diffusion_model.head, frames_at_once)
        return (da3_model,)
