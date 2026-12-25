"""GNM Head Prediction (workflows/gnm_head_fit, decision NNNN), run by the process runner in the `gnm` environment:
python run.py, with $COMFYFARM_JOB naming its job.json.

GNM Head Prediction (github.com/google/GNM) fits GNM Head, Google's parametric head, to a face in a plate. This script
runs its own steps, as its examples fit_gnm_to_video.py and fit_gnm_to_image.py put them together:

  1. the face is found and followed, and 729 landmarks are placed on it on every frame (GLR);
  2. each frame's head is guessed at once from its picture (GMR), then lined up with the landmarks;
  3. the fitter moves one identity, and each frame's expression, pose and place, until the head's own landmarks lie on
     the plate's; over a shot, a second pass smooths them in time.

What is the farm's own here: the weights come from the farm's weights folder with nothing fetched; the small landmark
model looks for the face over the whole frame, as the large one would take minutes on a CPU (it still does the rest);
frames where no face was found start from their neighbours' pose; a lens that is known is kept. The head comes back as
the farm's arrays (decision 0269), seen from a camera at the origin that looks down -Z, with that camera, the neutral
head, a picture of the fit on every frame, and its numbers as JSON and as a table of OpenXR blendshapes.

numpy is needed here; JAX, LiteRT, OpenCV, PIL and GNM are imported when they are needed, so the farm's tests can read
this file and run what it does around the model without them."""

from __future__ import annotations

import csv
import dataclasses
import json
import math
import os
import sys
import time
import types

import numpy as np

COMMIT = "69a73d4e70c0daacdb2af9e71cc8e52260868781"     # as environments/gnm pins it (21 December 2026)

HEAD = "gnm_head.npz"                           # models: in process.yaml, by file: it says where the others are
GMR = "gmr-v4/v4_0/tflite/gmr_head"             # beside gnm-v4/, each folder as its Hugging Face repository has it
GLR = {"large": "glr-v4/v4_0/tflite/glr_head_large", "small": "glr-v4/v4_0/tflite/glr_head_small"}
MAPPER = "gnm-expression-mapper-v4/v4_0/tflite/gnm_head_pca_to_openxr"
MODEL_FILES = ("metadata.json", "model.tflite")

SOLID = 128                     # a matte's value from which a pixel is the person's, to find their box
MARGIN = 0.25                   # around that box, as a part of its longer side: a face needs some room to be found
GREY = 127                      # what is painted over the frame outside it
AT_ONCE = 32                    # frames of the mesh worked out at a time
ARRAYS_GB = 8.0                 # the farm's own limit for an output's arrays (comfyfarm/adapters)
FLIP = np.diag([1.0, -1.0, -1.0])               # from a picture's axes (y down, z away) to the farm's (y up, z back)


class Stop(Exception):
    """What is wrong, said for the artist: the job fails with it."""


class Cancelled(Exception):
    """The farm asked the run to stop."""


class Job:
    """job.json, and the files the farm watches."""

    def __init__(self, path: str):
        with open(path, encoding="utf-8") as f:
            self.d = json.load(f)
        self.params = self.d.get("params") or {}
        self.weights = self.d.get("weights") or {}      # from the farm's weights folder, by file (0283)
        self.writes = self.d.get("writes") or {}
        self.warnings: list[str] = []
        self.progress, self.stage = 0.0, ""

    def event(self, progress: float | None = None, stage: str | None = None) -> None:
        self.progress = self.progress if progress is None else max(progress, self.progress)
        self.stage = self.stage if stage is None else stage
        with open(self.d["events"], "a", encoding="utf-8") as f:
            f.write(json.dumps({"progress": round(self.progress, 4), "stage": self.stage}) + "\n")

    def result(self, **r) -> None:
        with open(self.d["result"], "w", encoding="utf-8") as f:
            json.dump(r, f)

    def carry_on(self) -> None:
        if os.path.exists(self.d["cancel"]):
            raise Cancelled

    def images(self, name: str | None = None) -> tuple[list[str], list[int] | None]:
        """An image input's files in order, and their frame numbers. No name: the plate."""
        given = (self.d.get("input") if name is None else (self.d.get("inputs") or {}).get(name)) or {}
        return list(given.get("files") or []), given.get("numbers")


# ---------------------------------------------------------------- the weights
def weights_folders(job: Job, landmarks: str) -> dict:
    """The head's file and each model's folder, every file the run loads checked to be there."""
    head = job.weights.get(HEAD)
    if not head:
        raise Stop(f"The farm gave this run no {HEAD}: the manager and this machine run different versions of the "
                   f"farm's code. Update both.")
    root = os.path.dirname(os.path.dirname(os.path.dirname(head)))          # .../gnm, from gnm-v4/v4_0/gnm_head.npz
    found = {"head": head}
    for name, folder in (("gmr", GMR), ("landmarks", GLR[landmarks]), ("finder", GLR["small"]), ("mapper", MAPPER)):
        found[name] = os.path.join(root, *folder.split("/"))
        missing = [f for f in MODEL_FILES if not os.path.isfile(os.path.join(found[name], f))]
        if missing:
            raise Stop(f"GNM's weights are not all there: {found[name]} has no {' or '.join(missing)}. Copy the whole "
                       f"folder from Hugging Face (README, Parameters for gnm_head_fit): tell the farm's admin.")
    return found


# ---------------------------------------------------------------- the frames
def box_of(mask: np.ndarray) -> tuple[int, int, int, int] | None:
    """The box (x0, y0, x1, y1) around a matte's person, None when it has none."""
    solid = mask >= SOLID
    rows, cols = np.flatnonzero(solid.any(axis=1)), np.flatnonzero(solid.any(axis=0))
    if not len(rows):
        return None
    return int(cols[0]), int(rows[0]), int(cols[-1]) + 1, int(rows[-1]) + 1


def only_the_person(frame: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """The frame with grey outside the box around the matte's person: anyone else is out of it, and the person's own
    outline isn't cut, which the models would see as an edge. All grey where the matte is empty."""
    box = box_of(mask)
    out = np.full_like(frame, GREY)
    if box is None:
        return out
    pad = int(round(MARGIN * max(box[2] - box[0], box[3] - box[1])))
    y0, y1, x0, x1 = max(0, box[1] - pad), box[3] + pad, max(0, box[0] - pad), box[2] + pad
    out[y0:y1, x0:x1] = frame[y0:y1, x0:x1]
    return out


def read_frames(job: Job, plates: list[str], mattes: list[str], numbers: list[int]) -> tuple[np.ndarray, np.ndarray]:
    """(frames, height, width, 3) as they are, for the picture of the fit, and as the models see them."""
    from PIL import Image
    if mattes and len(mattes) != len(plates):
        raise Stop(f"The matte has {len(mattes)} frames and the input {len(plates)}: give it on the same frames.")
    frames, empty = [], []
    seen = [] if mattes else frames
    for i, path in enumerate(plates):
        job.carry_on()
        with Image.open(path) as im:
            frame = np.asarray(im.convert("RGB"))
        if frames and frame.shape != frames[0].shape:
            raise Stop(f"Frame {numbers[i]} of the input is {frame.shape[1]} x {frame.shape[0]} and the first is "
                       f"{frames[0].shape[1]} x {frames[0].shape[0]}: every frame needs to be the same size.")
        frames.append(frame)
        if mattes:
            with Image.open(mattes[i]) as im:
                mask = np.asarray(im.convert("RGB").convert("L"))
            if mask.shape != frame.shape[:2]:
                if abs(mask.shape[1] / mask.shape[0] - frame.shape[1] / frame.shape[0]) > 0.02:
                    raise Stop(f"The matte isn't the same shape as the input at frame {numbers[i]}: {mask.shape[1]} x "
                               f"{mask.shape[0]} for {frame.shape[1]} x {frame.shape[0]}.")
                mask = np.asarray(Image.fromarray(mask).resize((frame.shape[1], frame.shape[0])))
            if box_of(mask) is None:
                empty.append(numbers[i])
            seen.append(only_the_person(frame, mask))
    if mattes and len(empty) == len(plates):
        raise Stop("The matte is empty on every frame: it is white on the person to fit, black elsewhere.")
    if empty:
        job.warnings.append(f"The matte is empty on {said(empty)}: the head there is only carried from the frames "
                            f"around.")
    return np.stack(frames), np.stack(seen) if mattes else np.stack(frames)


def said(numbers: list[int]) -> str:
    """Frame numbers for a person: `frame 1004`, `frames 1004-1010, 1015`."""
    runs: list[list[int]] = []
    for n in numbers:
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    shown = ", ".join(f"{a}-{b}" if a != b else str(a) for a, b in runs[:8]) + (" and more" if len(runs) > 8 else "")
    return f"frame{'s' if len(numbers) != 1 else ''} {shown}"


# ---------------------------------------------------------------- frames with no face
def slerp(a: np.ndarray, b: np.ndarray, t: float) -> np.ndarray:
    """Between two rotations given as axis and angle, (joints, 3) each."""
    from scipy.spatial.transform import Rotation
    ra, rb = Rotation.from_rotvec(a), Rotation.from_rotvec(b)
    return (ra * Rotation.from_rotvec((ra.inv() * rb).as_rotvec() * t)).as_rotvec()


def fill(values: dict, found: np.ndarray) -> dict:
    """Each frame's `expression`, `rotations` and `translation`, those of a frame with no face taken from the frames
    around it: between the two, or the nearest at an end. A fit started from nothing there would drag its neighbours."""
    have = np.flatnonzero(found)
    out = {k: np.array(v) for k, v in values.items()}
    for i in np.flatnonzero(~found):
        after = int(np.searchsorted(have, i))
        a, b = have[max(after - 1, 0)], have[min(after, len(have) - 1)]
        t = 0.0 if a == b else (i - a) / (b - a)
        for k in ("expression", "translation"):
            out[k][i] = (1 - t) * values[k][a] + t * values[k][b]
        out["rotations"][i] = slerp(values["rotations"][a], values["rotations"][b], t)
    return out


# ---------------------------------------------------------------- GNM
def openxr_module():
    """GNM opens its small expression mapper with TensorFlow's Lite interpreter, the one thing it uses TensorFlow for
    here. LiteRT, which runs its other models, has the same interpreter: half a gigabyte less to install. It stands in
    for TensorFlow only while GNM's module is imported: others look whether TensorFlow is loaded, and would use it."""
    from ai_edge_litert.interpreter import Interpreter
    if "tensorflow" in sys.modules:
        from gnm.shape.conversion.openxr import openxr_conversion
        return openxr_conversion
    module = types.ModuleType("tensorflow")
    module.lite = types.SimpleNamespace(Interpreter=Interpreter)
    sys.modules["tensorflow"] = module
    try:
        from gnm.shape.conversion.openxr import openxr_conversion
    finally:
        del sys.modules["tensorflow"]
    return openxr_conversion


def load(job: Job, folders: dict) -> dict:
    """GNM's head and models. Its landmark and mesh models run on the CPU, as GNM runs them; the fitter on the GPU."""
    os.environ.setdefault("XLA_PYTHON_CLIENT_PREALLOCATE", "false")         # else JAX takes 75% of the card at once
    import jax
    if jax.default_backend() != "gpu":
        raise Stop("GNM's fitter found no GPU on this machine (JAX sees none): check the NVIDIA driver.")
    from gnm.prediction import gnm_loader
    from gnm.prediction.predictors import gmr, landmarks
    from gnm.prediction.predictors.backends import tflite
    from gnm.shape import gnm_numpy
    openxr_conversion = openxr_module()

    class Told(tflite.TFLiteBackend):
        """Stops between two pictures when the farm asks."""

        def __call__(self, inputs, *, signature):
            job.carry_on()
            return super().__call__(inputs, signature=signature)

    options = tflite.TFLiteOptions(num_threads=max(1, min(16, (os.cpu_count() or 2) - 1)))

    def model(cls, folder, **more):
        return cls.from_custom_dir(folder, backend_cls=Told, backend_options=options, **more)
    head = gnm_numpy.GNM.from_custom_file(folders["head"])
    gnm_loader.register_fitter_vertex_groups(head)
    finder = model(landmarks.LandmarkModel, folders["finder"])
    return {"head": head, "finder": finder,
            "landmarks": finder if folders["landmarks"] == folders["finder"]
            else model(landmarks.LandmarkModel, folders["landmarks"]),
            "gmr": model(gmr.GMRModel, folders["gmr"], signature="inference_with_camera_to_image"),
            "openxr": openxr_conversion.OpenXRConversion(gnm_numpy.GNMMajorVersion.V4, model_path=folders["mapper"])}


def stages_of(presets, video: bool, steps: int) -> tuple:
    """GNM's own stages, with this many steps each."""
    stages = []
    for stage in presets.video_preset() if video else presets.single_image_preset():
        more = {}
        if hasattr(stage.sampler, "steps_per_chunk"):
            more["sampler"] = dataclasses.replace(stage.sampler, steps_per_chunk=steps)
        stages.append(dataclasses.replace(stage, num_steps=steps, learning_rate=presets.warmup_cosine_schedule(steps),
                                          **more))
    return tuple(stages)


def fit(job: Job, models: dict, frames: np.ndarray, focal_px: float | None, steps: int, times: dict) -> dict:
    """GNM Head on every frame, in the camera's space with a picture's axes (x right, y down, z away), in metres:
    `points`, `rest`, the coefficients, the lens, which frames had a face and how far the landmarks are from the
    plate's."""
    import jax.numpy as jnp
    from gnm.prediction.fitter import camera, collection, first_order_fitter, forward, loggers, parameter_container
    from gnm.prediction.fitter import parameters as gnm_parameters
    from gnm.prediction.fitter.losses import face_losses
    from gnm.prediction.fitter.processors import (box, gmr, image_io, intrinsics, landmark_weights, landmarks,
                                                  pnp_initializer)
    from gnm.prediction.fitter.scenarios import collection_builder, presets, scenario
    from gnm.prediction.predictors.detectors import sliding_window_detector
    from gnm.prediction.predictors.trackers import landmark_tracker
    from gnm.shape import gnm_jax
    head, count, video = models["head"], len(frames), len(frames) > 1
    height, width = frames.shape[1:3]
    head_jax = gnm_jax.GNM.from_gnm(head)

    class Following:
        """In place of the bar GNM draws as it follows the face."""

        def __init__(self, video, **_k):
            self.video = video

        def __iter__(self):
            for i, frame in enumerate(self.video):
                job.carry_on()
                job.event(0.08 + 0.32 * i / count, f"following the face: frame {i + 1} of {count}")
                yield frame
    landmark_tracker.tqdm = types.SimpleNamespace(tqdm=Following)

    class Fitting(loggers.Logger):
        """How far the fitter is; its steps are what the job's time is mostly made of."""

        def on_stage_start(self, stage_index, stage_config, params, num_steps=None):
            self.total, self.stage = num_steps or steps, stage_index
            self.of = len(plan)

        def on_step_end(self, stage_index, step_index, params, loss, loss_dict, metrics=None):
            if step_index % 25:
                return
            job.carry_on()
            float(loss)                         # waits for the card, so the steps told are done
            part = (self.stage + step_index / self.total) / self.of
            what = "fitting the head" if self.stage == 0 else "smoothing it over the shot"
            job.event(0.58 + 0.32 * part, f"{what}: step {step_index} of {self.total}")

    kind = scenario.Scenario.SINGLE_PERSON_VIDEO if video else scenario.Scenario.SINGLE_PERSON_IMAGE
    lens = None
    if focal_px:
        lens = camera.Camera.create(image_size=(width, height), focal_length=(focal_px, focal_px),
                                    optimize_focal_length=False,
                                    sharing=parameter_container.ParameterSharing.PER_VIEW,
                                    intrinsics_sharing=parameter_container.ParameterSharing.PER_VIEW)
    builder = collection_builder.CollectionBuilder.from_scenario(
        kind, gnm_np=head, camera=lens, image_processor=image_io.ImageProcessor.from_images(list(frames)))
    finder = sliding_window_detector.SlidingWindowDetector(model=models["finder"])
    plan = stages_of(presets, video, steps)
    seen, params = collection.Collection(), gnm_parameters.FittingParameters()

    def go(name, progress, stage, *processors):
        nonlocal seen, params
        job.carry_on()
        job.event(progress, stage)
        start = time.monotonic()
        for p in processors:
            seen, params = p.process(seen, params)
        times[name] = round(time.monotonic() - start, 1)
        print(f"{name}: {times[name]:.1f} s", flush=True)

    go("finding the face", 0.06, "looking for the face", builder.processors[0],
       box.DetectorTrackerBoxProcessor(tracker=landmark_tracker.LandmarkTracker(
           model=models["landmarks"], detector=finder, verbose=True)))
    found = np.asarray(seen.boxes.mask).reshape(-1)
    if not found.any():
        raise Stop("GNM found no face in the input. Give frames where the face is seen, or a Matte of the person.")
    confidence = np.asarray(seen.boxes.confidence, np.float64).reshape(-1)
    go("landmarks", 0.42, "placing the landmarks", landmarks.DenseLandmarksProcessor(
        model=models["landmarks"], refinement_steps=1 if video else 0),
       *builder.processors[1:], landmark_weights.OutOfFrameWeightsProcessor(),
       *(() if focal_px else (intrinsics.IntrinsicsFromImageSizeProcessor(),)))
    go("first guess", 0.50, "making a first guess of the head",
       gmr.GMRProcessor(model=models["gmr"], gnm_np=head), pnp_initializer.GNMPnPInitializer(gnm_np=head))
    if not found.all():
        g = params.gnm
        now = {k: np.asarray(getattr(g, k).value)[0, :, 0] for k in ("expression", "rotations", "translation")}
        for k, v in fill(now, found).items():
            p = getattr(g, k)
            g = g.replace(**{k: p.replace(value=jnp.asarray(v[None, :, None], p.value.dtype))})
        params = params.replace(gnm=g)
    go("fitting", 0.56, "fitting the head (the first steps compile)", first_order_fitter.FirstOrderFitter(
        stages=plan, losses=face_losses.build_face_loss(gnm_np=head), logger=Fitting(),
        forward_fn=lambda parameters, collection: forward.landmark_fitting_forward(
            gnm_jnp=head_jax, parameters=parameters, collection=collection)))

    g, cam = params.gnm.broadcast_to((1, count, 1)), params.camera
    out = {k: np.asarray(getattr(g, k).value, np.float32)[0, :, 0]
           for k in ("identity", "expression", "rotations", "translation")}
    extrinsics, k = (np.asarray(m, np.float64).reshape(-1, *m.shape[-2:])[0] for m in cam.get_opencv_matrices())
    out["identity"] = out["identity"][0]
    points = np.concatenate([
        head(identity=np.repeat(out["identity"][None], len(out["expression"][i:i + AT_ONCE]), axis=0),
             expression=out["expression"][i:i + AT_ONCE], rotations=out["rotations"][i:i + AT_ONCE],
             translation=out["translation"][i:i + AT_ONCE]) for i in range(0, count, AT_ONCE)])
    out["points"] = (points @ extrinsics[:3, :3].T + extrinsics[:3, 3]).astype(np.float32)
    out["rest"] = np.asarray(head(identity=out["identity"]), np.float32)
    out["focal_px"] = float(k[0, 0])
    marks = seen.landmarks
    indices = np.asarray(models["landmarks"].decoder.metadata.landmark_indices)
    use = np.asarray(marks.mask)[0, :, 0] & (np.asarray(marks.weights)[0, :, 0] > 0)
    apart = np.linalg.norm(project(out["points"][:, indices], out["focal_px"], width, height)
                           - np.asarray(marks.points)[0, :, 0], axis=-1)
    out["error_px"] = np.array([np.median(a[u]) if u.any() else np.nan for a, u in zip(apart, use)])
    out["found"], out["confidence"] = found, confidence
    out["blendshapes"], out["blendshape_names"] = blendshapes(models, out)
    return out


def blendshapes(models: dict, fitted: dict) -> tuple[np.ndarray, list[str]]:
    """The 68 OpenXR blendshapes of every frame, 0 to 1, the eyes' look from their joints."""
    names, to = list(models["head"].joint_names), models["openxr"]
    values = to.pca_to_openxr(fitted["expression"],
                              left_eye_rotation=fitted["rotations"][:, names.index("left_eye")],
                              right_eye_rotation=fitted["rotations"][:, names.index("right_eye")])
    return np.asarray(values, np.float32), list(to.output_expression_names)


def mesh_of(models: dict) -> dict:
    """The head's faces, four points each, their UVs and which are skin."""
    head = models["head"]
    skin = np.zeros(len(head.quads), bool)
    skin[np.asarray(head.quad_indices_for_group("skin"))] = True
    return {"faces": np.asarray(head.quads, np.int32), "uvs": np.asarray(head.quad_uvs_udim, np.float32),
            "skin": skin, "joints": list(head.joint_names)}


# ---------------------------------------------------------------- the picture of the fit
def project(points: np.ndarray, focal: float, width: int, height: int) -> np.ndarray:
    """Points in the camera's space, with a picture's axes, to its pixels."""
    z = np.maximum(points[..., 2:], 1e-6)
    return points[..., :2] / z * focal + np.array([width / 2, height / 2])


def draw(frame: np.ndarray, points: np.ndarray, faces: np.ndarray, focal: float) -> np.ndarray:
    """The faces that look at the camera, as lines over the frame."""
    import cv2
    at = project(points, focal, frame.shape[1], frame.shape[0])
    a, b, c, d = (at[faces[:, k]] for k in range(4))
    # Counter-clockwise from outside is clockwise in a picture, whose y goes down: a negative area is turned to us.
    area = (c[:, 0] - a[:, 0]) * (d[:, 1] - b[:, 1]) - (c[:, 1] - a[:, 1]) * (d[:, 0] - b[:, 0])
    front = faces[(area < 0) & (points[faces][..., 2] > 0).all(axis=1)]
    if not len(front):
        return frame
    lines = np.clip(np.round(at[front] * 16), -2 ** 24, 2 ** 24).astype(np.int32)       # 1/16 of a pixel
    over = frame.copy()
    cv2.polylines(over, list(lines[:, :, None]), True, (40, 230, 190), 1, cv2.LINE_AA, 4)
    # The smaller the head, the closer its lines: they are fainter then, or the face under them couldn't be seen.
    apart = float(np.median(np.linalg.norm(at[front[:, 1]] - at[front[:, 0]], axis=1)))
    strength = min(0.6, max(0.2, 0.1 * apart))
    return cv2.addWeighted(over, strength, frame, 1 - strength, 0)


# ---------------------------------------------------------------- what comes back
def leave(path: str, **arrays) -> None:
    """The arrays of an output, whole or not at all: saved under another name, then renamed."""
    part = os.path.splitext(path)[0] + ".part.npz"          # numpy adds .npz to any other ending
    np.savez(part, **arrays)
    os.replace(part, path)


def write_json(path: str, d: dict) -> None:
    with open(path + ".part", "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(path + ".part", path)


def write_table(path: str, numbers: list[int], names: list[str], values: np.ndarray) -> None:
    with open(path + ".part", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["frame", *names])
        w.writerows([n, *(f"{x:.5f}" for x in row)] for n, row in zip(numbers, values))
    os.replace(path + ".part", path)


def focal_of(p: dict, width: int) -> float | None:
    """The lens in pixels of the frame, None to let GNM work it out."""
    focal, filmback = float(p.get("focal_length") or 0), float(p.get("filmback") or 0)
    if not focal:
        return None
    if not filmback:
        raise Stop("Give the Filmback width with the Focal length: a focal length says nothing without it.")
    return focal / filmback * width


# ---------------------------------------------------------------- the run
def run(job: Job, loader=load, fitter=fit) -> None:
    p = job.params
    fps, steps = float(p.get("fps") or 24), int(p.get("steps") or 2000)
    outputs = (job.writes.get("geometry") or {}).get("outputs") or {}
    if not {"head", "neutral", "camera"} <= set(outputs):
        raise Stop("The job names no head, neutral or camera output: the definition's writes.geometry is not whole.")
    plates, numbers = job.images()
    if not plates:
        raise Stop("The job has no input frames.")
    numbers = [int(n) for n in numbers] if numbers else list(range(1, len(plates) + 1))
    folders = weights_folders(job, "small" if p.get("landmarks") == "small" else "large")
    started = time.monotonic()
    job.event(0.01, "reading the frames")
    frames, seen = read_frames(job, plates, job.images("matte")[0], numbers)
    height, width = frames.shape[1:3]
    known = focal_of(p, width)
    times: dict = {}
    job.event(0.03, "loading GNM")
    try:
        models = loader(job, folders)
        times["loading"] = round(time.monotonic() - started, 1)
        mesh = mesh_of(models)
        gigabytes = len(plates) * models["head"].num_vertices * 12 / 1e9
        if gigabytes > ARRAYS_GB:
            raise Stop(f"{len(plates)} frames of the head are {gigabytes:.1f} GB, more than the {ARRAYS_GB:g} the farm "
                       f"writes: give a shorter range.")
        done = fitter(job, models, seen, known, steps, times)
    except (Stop, Cancelled):
        raise
    except Exception as e:      # XlaRuntimeError among them, without importing JAX here
        if "RESOURCE_EXHAUSTED" in str(e) or "out of memory" in str(e).lower():
            raise Stop("The GPU ran out of memory: something else holds the card, or it is too small. Send the job to "
                       "another machine.") from e
        raise
    if not (np.isfinite(done["points"]).all() and np.isfinite(done["rest"]).all()):
        raise Stop("GNM's fit fell apart (its points are no longer numbers). Check that the face is clearly seen, and "
                   "give the lens if it is known. Nothing was written.")
    lost = [n for n, f in zip(numbers, done["found"]) if not f]
    if lost:
        job.warnings.append(f"No face was found on {said(lost)}: the head there is only carried from the frames "
                            f"around.")
    if known is None:
        job.warnings.append("GNM worked the lens out itself, so the head's distance and size are a guess: give the "
                            "Focal length and Filmback width for a head that sits in the shot's own camera.")

    job.event(0.91, "writing the head")
    leave(outputs["head"]["path"], points=(done["points"] @ FLIP).astype(np.float32), faces=mesh["faces"],
          face_uvs=mesh["uvs"].reshape(-1, 2), frames=np.asarray(numbers), fps=np.asarray(fps))
    leave(outputs["neutral"]["path"], points=done["rest"], faces=mesh["faces"], face_uvs=mesh["uvs"].reshape(-1, 2))
    leave(outputs["camera"]["path"], camera_to_world=np.repeat(np.eye(4)[None], len(numbers), axis=0),
          focal_px=np.asarray(done["focal_px"]), width=np.asarray(width), height=np.asarray(height),
          frames=np.asarray(numbers), fps=np.asarray(fps))
    lens = "the lens it was given" if known else "a lens GNM worked out"
    write_json(os.path.splitext(outputs["camera"]["path"])[0] + ".json", {
        "note": f"The camera the head was fitted from, at the origin and still, with {lens}"})

    from PIL import Image
    skin = mesh["faces"][mesh["skin"]]
    for i, frame in enumerate(frames):
        job.carry_on()
        picture = draw(frame, done["points"][i], skin, done["focal_px"])
        Image.fromarray(picture).save(os.path.join(job.d["output_dir"], f"{job.d['frames_prefix']}_{i + 1:05d}.png"),
                                      compress_level=1)
        job.event(0.92 + 0.07 * (i + 1) / len(frames), f"drawing the fit: frame {i + 1} of {len(frames)}")

    report = job.writes.get("file") or {}
    if report.get("dir") and report.get("prefix"):
        base = os.path.join(report["dir"], report["prefix"])
        write_table(f"{base}.blendshapes.csv", numbers, done["blendshape_names"], done["blendshapes"])
        write_json(f"{base}.json", {
            "model": {"name": "GNM Head v4 and GNM Head Prediction", "source": "https://github.com/google/GNM",
                      "commit": COMMIT, "licence": "Apache-2.0"},
            "frames": numbers, "fps": fps, "size": [width, height],
            "focal_px": round(done["focal_px"], 3), "lens": "given" if known else "worked out",
            "settings": {k: p.get(k) for k in ("landmarks", "steps", "focal_length", "filmback")},
            "seconds": round(time.monotonic() - started, 1), "timings": times, "warnings": job.warnings,
            # Per frame: was a face found, how sure the landmark model was (1 is sure), and the median distance in
            # pixels of the head's landmarks from the plate's (null with no face).
            "face_found": [bool(x) for x in done["found"]],
            "confidence": [round(float(x), 4) for x in done["confidence"]],
            "error_px": [None if math.isnan(x) else round(float(x), 3) for x in done["error_px"]],
            # GNM's own parameters, in a picture's axes (y down, z away), metres and radians: they make the same
            # head again with GNM.
            "gnm": {"joints": mesh["joints"], **{k: np.round(done[k].astype(np.float64), 6).tolist()
                                                 for k in ("identity", "expression", "rotations", "translation")}}})
    job.event(1.0, "done: the farm writes the USDs")


def main() -> int:
    job = Job(os.environ["COMFYFARM_JOB"])
    try:
        run(job)
    except Stop as e:
        print(e, file=sys.stderr, flush=True)
        job.result(error=str(e), warnings=job.warnings)
        return 1
    except Cancelled:
        return 0                        # the farm ends the job
    job.result(warnings=job.warnings)
    return 0


if __name__ == "__main__":
    sys.exit(main())
